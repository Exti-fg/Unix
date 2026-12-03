#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/version.h>
#include <linux/workqueue.h>
#include <linux/random.h>
#include <linux/sched.h>
#include <linux/wait.h>
#include <linux/jiffies.h>
#include <linux/mutex.h>
#include <linux/uaccess.h>
#include <linux/string.h>

#define PROC_NAME "tsulab"

#define MAX_WORKS 256
#define MAX_STAGES 100

static int nworks = 5;
static int max_active = 2;
module_param(nworks, int, 0444);
module_param(max_active, int, 0444);

enum work_state { W_QUEUED, W_RUNNING, W_DONE, W_ABORTED, W_CANCELLED };
static const char * const state_name[] = {
	"queued", "running", "done", "aborted", "cancelled"
};

struct long_work {
	struct work_struct work;
	int id;
	int stages;
	int stage_ms;
	int cur_stage;
	enum work_state state;
};

static struct proc_dir_entry *proc_file;
static struct workqueue_struct *tsulab_wq;

static struct long_work works[MAX_WORKS];
static int works_cnt;
static DEFINE_MUTEX(works_lock);
static DECLARE_WAIT_QUEUE_HEAD(stop_wq);
static atomic_t stopping = ATOMIC_INIT(0);

static void long_work_fn(struct work_struct *w)
{
	struct long_work *lw = container_of(w, struct long_work, work);
	int stage;

	for (stage = 1; stage <= lw->stages; stage++) {
		mutex_lock(&works_lock);
		if (atomic_read(&stopping)) {
			mutex_unlock(&works_lock);
			goto aborted;
		}
		lw->state = W_RUNNING;
		lw->cur_stage = stage;
		mutex_unlock(&works_lock);

		pr_info("tsulab: work %d: stage %d/%d\n",
			lw->id, stage, lw->stages);
		if (wait_event_timeout(stop_wq, atomic_read(&stopping),
				       msecs_to_jiffies(lw->stage_ms)))
			goto aborted;
	}

	mutex_lock(&works_lock);
	lw->state = W_DONE;
	mutex_unlock(&works_lock);
	pr_info("tsulab: work %d: finished\n", lw->id);
	return;

aborted:
	mutex_lock(&works_lock);
	lw->state = lw->cur_stage ? W_ABORTED : W_CANCELLED;
	mutex_unlock(&works_lock);
	pr_info("tsulab: work %d: %s at stage %d/%d\n",
		lw->id, state_name[lw->state], lw->cur_stage, lw->stages);
}

static int add_work(int stages)
{
	struct long_work *lw;

	mutex_lock(&works_lock);
	if (works_cnt == MAX_WORKS) {
		mutex_unlock(&works_lock);
		return -ENOSPC;
	}

	lw = &works[works_cnt];
	lw->id = works_cnt + 1;
	lw->stages = stages;
	lw->stage_ms = 1000 + get_random_u32() % 1500;
	lw->state = W_QUEUED;
	lw->cur_stage = 0;
	INIT_WORK(&lw->work, long_work_fn);
	queue_work(tsulab_wq, &lw->work);
	works_cnt++;
	pr_info("tsulab: queue work %d (stages=%d, stage=%d ms)\n",
		lw->id, lw->stages, lw->stage_ms);
	mutex_unlock(&works_lock);
	return 0;
}

static int tsulab_show(struct seq_file *m, void *v)
{
	int i;

	mutex_lock(&works_lock);
	seq_printf(m, "Works (%d, max_active=%d):\n", works_cnt, max_active);
	for (i = 0; i < works_cnt; i++) {
		struct long_work *lw = &works[i];

		seq_printf(m, "  work %d: %-9s stage %d/%d (%d ms/stage)\n",
			   lw->id, state_name[lw->state], lw->cur_stage,
			   lw->stages, lw->stage_ms);
	}
	mutex_unlock(&works_lock);
	return 0;
}

static int tsulab_open(struct inode *inode, struct file *file)
{
	return single_open(file, tsulab_show, NULL);
}

/* One write = one command, e.g. echo "add 4" | sudo tee /proc/tsulab */
static ssize_t tsulab_write(struct file *file, const char __user *buf,
			    size_t count, loff_t *pos)
{
	char command[64];
	char *arg;
	unsigned int stages;
	int ret;

	if (!count)
		return 0;
	if (count >= sizeof(command))
		return -E2BIG;
	if (copy_from_user(command, buf, count))
		return -EFAULT;
	if (memchr(command, '\0', count))
		return -EINVAL;
	command[count] = '\0';
	arg = strim(command);
	if (strncmp(arg, "add ", 4))
		return -EINVAL;
	arg = skip_spaces(arg + 4);
	if (kstrtouint(arg, 10, &stages) || stages < 1 || stages > MAX_STAGES)
		return -EINVAL;

	ret = add_work(stages);
	if (ret)
		return ret;
	return count;
}

#if LINUX_VERSION_CODE >= KERNEL_VERSION(5, 6, 0)
static const struct proc_ops proc_file_ops = {
	.proc_open = tsulab_open,
	.proc_read = seq_read,
	.proc_write = tsulab_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};
#else
static const struct file_operations proc_file_ops = {
	.open = tsulab_open,
	.read = seq_read,
	.write = tsulab_write,
	.llseek = seq_lseek,
	.release = single_release,
};
#endif

/* Here /proc is either not published yet, or already removed.
 * No new producer can enter add_work(). Never wait holding works_lock.
 */
static void stop_works(void)
{
	int i, done = 0, aborted = 0, cancelled = 0;

	atomic_set(&stopping, 1);
	wake_up_all(&stop_wq);
	for (i = 0; i < works_cnt; i++) {
		struct long_work *lw = &works[i];

		if (cancel_work_sync(&lw->work)) {
			lw->state = W_CANCELLED;
			pr_info("tsulab: work %d: cancelled (never started)\n",
				lw->id);
		}
		switch (lw->state) {
		case W_DONE:      done++; break;
		case W_ABORTED:   aborted++; break;
		case W_CANCELLED: cancelled++; break;
		default:          WARN_ON_ONCE(1); break;
		}
	}
	destroy_workqueue(tsulab_wq);
	pr_info("tsulab: all works stopped: done=%d aborted=%d cancelled=%d (total %d)\n",
		done, aborted, cancelled, works_cnt);
}

static int __init tsulab_init(void)
{
	int i, ret;

	if (nworks < 1 || nworks > MAX_WORKS ||
	    max_active < 1 || max_active > WQ_MAX_ACTIVE)
		return -EINVAL;

	tsulab_wq = alloc_workqueue("tsulab_wq", WQ_UNBOUND, max_active);
	if (!tsulab_wq)
		return -ENOMEM;
	for (i = 0; i < nworks; i++) {
		ret = add_work(3 + get_random_u32() % 4);
		if (ret)
			goto fail;
	}
	proc_file = proc_create(PROC_NAME, 0644, NULL, &proc_file_ops);
	if (!proc_file) {
		ret = -ENOMEM;
		goto fail;
	}
	pr_info("Welcome to the Tomsk State University\n");
	return 0;

fail:
	stop_works();
	return ret;
}

static void __exit tsulab_exit(void)
{
	proc_remove(proc_file);
	stop_works();
	pr_info("Tomsk State University forever!\n");
}

module_init(tsulab_init);
module_exit(tsulab_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("Student");
MODULE_DESCRIPTION("TSU lab: read work status and submit staged jobs via /proc/tsulab");
