import asyncio
import json
import os
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from typing import Annotated

from aiokafka import AIOKafkaProducer
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from storage import batch_status, create_batch, finish_job, initialize

TOPIC = 'expenses.jobs'
PARTITIONS = 6


@asynccontextmanager
async def lifespan(app):
    initialize()
    producer = AIOKafkaProducer(
        bootstrap_servers=os.getenv('KAFKA_SERVERS', 'kafka:9092'),
        acks='all',
        request_timeout_ms=5000,
    )
    try:
        await producer.start()
        partitions = await asyncio.wait_for(producer.partitions_for(TOPIC), timeout=15)
        if partitions != set(range(PARTITIONS)):
            raise RuntimeError(f'{TOPIC} must have exactly {PARTITIONS} partitions')
        app.state.producer = producer
        yield
    finally:
        await producer.stop()


app = FastAPI(title='Анализ расходов', lifespan=lifespan)


class ExpenseFile(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=150)]
    csv_text: Annotated[str, Field(min_length=1, max_length=50000)]


class Batch(BaseModel):
    files: Annotated[list[ExpenseFile], Field(min_length=1, max_length=24)]


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.post('/api/batches', status_code=202)
async def submit(batch: Batch):
    batch_id = uuid.uuid4().hex
    await asyncio.to_thread(create_batch, batch_id, batch.files)

    async def publish(index):
        message = json.dumps({'batch_id': batch_id, 'index': index}).encode()
        try:
            await asyncio.wait_for(app.state.producer.send_and_wait(
                TOPIC, message, partition=index % PARTITIONS), timeout=12)
        except Exception:
            await asyncio.to_thread(finish_job, batch_id, index, {
                'status': 'error', 'error': 'Could not confirm Kafka publication',
            })

    await asyncio.gather(*(publish(index) for index in range(len(batch.files))))
    return {'batch_id': batch_id, 'status_url': f'/api/batches/{batch_id}'}


@app.get('/api/batches/{batch_id}')
def status(batch_id: str):
    rows = batch_status(batch_id)
    if not rows:
        raise HTTPException(404, 'Batch not found')
    results = []
    workers = Counter()
    finished = []
    for row in rows:
        result = json.loads(row['result']) if row['result'] else {'status': 'pending'}
        if row['finished_at'] is not None:
            finished.append(row['finished_at'])
        if result.get('worker'):
            workers[result['worker']] += 1
        results.append({'index': row['job_index'], 'name': row['name'], **result})
    complete = len(finished) == len(rows)
    return {
        'complete': complete,
        'tasks_per_worker': dict(workers),
        'elapsed_seconds': round(max(0, max(finished) - rows[0]['created_at']), 3)
                           if complete else None,
        'results': results,
    }
