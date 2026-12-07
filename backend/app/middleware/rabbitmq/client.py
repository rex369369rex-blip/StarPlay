import json
import os
from contextlib import contextmanager

import pika


@contextmanager
def open_queue_channel(queue: str, *, arguments: dict | None = None):
    """建立 RabbitMQ 通道并声明目标队列。"""
    connection = pika.BlockingConnection(pika.ConnectionParameters(
        host=os.getenv("RABBITMQ_HOST", "rabbitmq"),
        port=int(os.getenv("RABBITMQ_PORT", "5672")),
        credentials=pika.PlainCredentials(
            os.getenv("RABBITMQ_USER", "starplay"),
            os.getenv("RABBITMQ_PASSWORD", "starplay-local"),
        ),
        socket_timeout=3,
        stack_timeout=6,
        blocked_connection_timeout=5,
        heartbeat=30,
    ))
    try:
        channel = connection.channel()
        channel.queue_declare(queue, durable=True, arguments=arguments)
        yield channel
    finally:
        if connection.is_open:
            connection.close()


def publish_json(queue: str, event: dict, *, message_id: str, arguments: dict | None = None) -> None:
    """发送持久化消息并等待 RabbitMQ 的发布确认。"""
    with open_queue_channel(queue, arguments=arguments) as channel:
        channel.confirm_delivery()
        channel.basic_publish(
            exchange="", routing_key=queue, mandatory=True,
            body=json.dumps(event).encode("utf-8"),
            properties=pika.BasicProperties(
                content_type="application/json", delivery_mode=2, message_id=message_id,
            ),
        )
