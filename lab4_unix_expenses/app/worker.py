import asyncio
import json
import os
import signal
import socket

from aiokafka import AIOKafkaConsumer, TopicPartition
from aiokafka.errors import CommitFailedError

from analysis import analyze
from storage import finish_job, pending_input


async def process(message, worker_name, delay):
    job = json.loads(message.value)
    batch_id, index = job['batch_id'], job['index']
    csv_text = await asyncio.to_thread(pending_input, batch_id, index)
    if csv_text is None:
        return
    if delay:
        await asyncio.sleep(delay)
    result = {'worker': worker_name, 'partition': message.partition}
    try:
        result.update(status='ok', **await asyncio.to_thread(analyze, csv_text))
    except ValueError as error:
        result.update(status='error', error=str(error))
    await asyncio.to_thread(finish_job, batch_id, index, result)
    print(f'{worker_name}: batch={batch_id} job={index} '
          f'partition={message.partition} {result["status"]}', flush=True)


async def main():
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stopping.set)
    worker_name = socket.gethostname()
    delay = min(3, max(0, float(os.getenv('DEMO_DELAY_SECONDS', '0'))))
    consumer = AIOKafkaConsumer(
        'expenses.jobs',
        bootstrap_servers=os.getenv('KAFKA_SERVERS', 'kafka:9092'),
        group_id='expenses-workers',
        client_id=worker_name,
        enable_auto_commit=False,
        auto_offset_reset='earliest',
    )
    try:
        await consumer.start()
        print(f'{worker_name}: joined expenses-workers', flush=True)
        while not stopping.is_set():
            try:
                message = await asyncio.wait_for(consumer.getone(), timeout=1)
            except asyncio.TimeoutError:
                continue
            await process(message, worker_name, delay)
            try:
                await consumer.commit({
                    TopicPartition(message.topic, message.partition): message.offset + 1
                })
            except CommitFailedError:
                print('Partition reassigned. A repeated delivery is safe.', flush=True)
    finally:
        await consumer.stop()


if __name__ == '__main__':
    asyncio.run(main())
