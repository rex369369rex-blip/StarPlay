import logging

import pika

from ...core.game_heat import GameHeat
from .client import publish_json


logger = logging.getLogger(__name__)
QUEUE = "game.heat"
QUEUE_ARGUMENTS = {"x-message-ttl": 2 * 60 * 60 * 1000}


def publish_game_heat(event: GameHeat | None) -> None:
    """投递已提交事务产生的热度事件，保留业务提交结果。"""
    if event is None:
        return
    try:
        publish_json(QUEUE, event.model_dump(mode="json"), message_id=event.operation, arguments=QUEUE_ARGUMENTS)
    except (pika.exceptions.AMQPError, OSError):
        logger.exception("Failed to publish game heat for %s", event.operation)
