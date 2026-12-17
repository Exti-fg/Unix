#include <linux/module.h>
#include <linux/blkdev.h>
#include <linux/bio.h>
#include <linux/version.h>

#define DEVICE_NAME "tsuzero"
#define SIZE_MIB 16

static struct gendisk *zero_disk;

static void zero_submit_bio(struct bio *bio)
{
	if (bio_op(bio) != REQ_OP_READ) {
		bio_io_error(bio);
		return;
	}

	zero_fill_bio(bio);
	bio_endio(bio);
}

static const struct block_device_operations zero_ops = {
	.owner = THIS_MODULE,
	.submit_bio = zero_submit_bio,
};

static int __init zero_init(void)
{
	int err;

#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 9, 0)
	struct queue_limits limits = { 0 };

	zero_disk = blk_alloc_disk(&limits, NUMA_NO_NODE);
	if (IS_ERR(zero_disk))
		return PTR_ERR(zero_disk);
#else
	zero_disk = blk_alloc_disk(NUMA_NO_NODE);
	if (!zero_disk)
		return -ENOMEM;
#endif

	strscpy(zero_disk->disk_name, DEVICE_NAME, DISK_NAME_LEN);
	zero_disk->fops = &zero_ops;
	zero_disk->flags |= GENHD_FL_NO_PART;
	set_disk_ro(zero_disk, true);

	set_capacity(zero_disk, SIZE_MIB * 1024 * 1024 / 512);

	err = add_disk(zero_disk);
	if (err) {
		put_disk(zero_disk);
		return err;
	}

	pr_info("tsuzero: read-only disk added (%d MiB)\n", SIZE_MIB);
	return 0;
}

static void __exit zero_exit(void)
{
	del_gendisk(zero_disk);
	put_disk(zero_disk);
	pr_info("tsuzero: disk removed\n");
}

module_init(zero_init);
module_exit(zero_exit);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Read-only block device returning zero bytes");
