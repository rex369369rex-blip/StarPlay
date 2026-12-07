import json
import logging
import time

import pika
from sqlalchemy.exc import InterfaceError, OperationalError

from .core.game_heat import get_heat_weights
from .middleware.rabbitmq.client import open_queue_channel
from .middleware.rabbitmq.game_heat import publish_game_heat
from .middleware.rabbitmq.game_interactions import QUEUE, QUEUE_ARGUMENTS
from .repositories.database_init import initialize_database
from .repositories.games import save_game_interaction


logger = logging.getLogger(__name__)


def consume_game_interaction(channel, delivery, properties, body) -> None:
    """在数据库事务成功提交后确认消息。"""
    heat = save_game_interaction(json.loads(body))
    publish_game_heat(heat)
    channel.basic_ack(delivery.delivery_tag)


def run_game_worker() -> None:
    """持续消费互动消息，连接故障时等待并重连。"""
    get_heat_weights()
    initialize_database()
    while True:
        try:
            with open_queue_channel(QUEUE, arguments=QUEUE_ARGUMENTS) as channel:
                channel.basic_qos(prefetch_count=1)
                channel.basic_consume(QUEUE, consume_game_interaction)
                logger.info("Consuming %s", QUEUE)
                channel.start_consuming()
        except (pika.exceptions.AMQPError, OperationalError, InterfaceError, OSError):
            # 关闭通道会把尚未确认的消息退回队列。
            logger.exception("Interaction consumer interrupted; retrying")
            time.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_game_worker()
