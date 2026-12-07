import json
import logging
import time

import pika
from sqlalchemy.exc import InterfaceError, OperationalError

from .core.game_heat import get_heat_weights, record_game_heat
from .core.game_queue import QUEUE, open_game_queue_channel
from .repositories.games import save_game_interaction


logger = logging.getLogger(__name__)


def consume_game_interaction(channel, delivery, properties, body) -> None:
    """在数据库事务成功提交后确认消息。"""
    heat = save_game_interaction(json.loads(body))
    record_game_heat(heat)
    channel.basic_ack(delivery.delivery_tag)


def run_game_worker() -> None:
    """持续消费互动消息，连接故障时等待并重连。"""
    get_heat_weights()
    while True:
        try:
            with open_game_queue_channel() as channel:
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
