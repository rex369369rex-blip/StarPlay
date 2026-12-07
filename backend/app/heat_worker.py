import logging
import time

import pika
from pydantic import ValidationError
from redis import RedisError

from .core.game_heat import GameHeat
from .middleware.rabbitmq.client import open_queue_channel
from .middleware.rabbitmq.game_heat import QUEUE, QUEUE_ARGUMENTS
from .middleware.redis.game_heat import record_game_heat


logger = logging.getLogger(__name__)


def consume_game_heat(channel, delivery, properties, body: bytes) -> None:
    try:
        event = GameHeat.model_validate_json(body)
    except ValidationError:
        logger.warning("Rejecting invalid game heat message %s", properties.message_id)
        channel.basic_reject(delivery.delivery_tag, requeue=False)
        return

    record_game_heat(event)
    channel.basic_ack(delivery.delivery_tag)


def run_heat_worker() -> None:
    while True:
        try:
            with open_queue_channel(QUEUE, arguments=QUEUE_ARGUMENTS) as channel:
                channel.basic_qos(prefetch_count=1)
                channel.basic_consume(QUEUE, consume_game_heat)
                logger.info("Consuming %s", QUEUE)
                channel.start_consuming()
        except (pika.exceptions.AMQPError, RedisError, OSError):
            # Closing the channel requeues the unacknowledged message.
            logger.exception("Heat consumer interrupted; retrying")
            time.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_heat_worker()
