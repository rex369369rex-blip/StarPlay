from .client import publish_json


QUEUE = "game.interactions"
QUEUE_ARGUMENTS = {"x-single-active-consumer": True}


def publish_game_interaction(event: dict) -> None:
    publish_json(QUEUE, event, message_id=event["id"], arguments=QUEUE_ARGUMENTS)
