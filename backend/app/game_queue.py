import json
import os
from contextlib import contextmanager

import pika


QUEUE = "game.interactions"


@contextmanager
def game_channel():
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
        channel.queue_declare(QUEUE, durable=True, arguments={"x-single-active-consumer": True})
        yield channel
    finally:
        if connection.is_open:
            connection.close()


def publish_interaction(event):
    with game_channel() as channel:
        channel.confirm_delivery()
        channel.basic_publish(
            exchange="", routing_key=QUEUE, mandatory=True,
            body=json.dumps(event).encode("utf-8"),
            properties=pika.BasicProperties(
                content_type="application/json", delivery_mode=2, message_id=event["id"],
            ),
        )
