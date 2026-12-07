import json
import logging
import time

import pika
import pymysql

from .db import mysql
from .game_queue import QUEUE, game_channel


logger = logging.getLogger(__name__)


def apply_interaction(event):
    user_id, interaction_id, slug = event["user_id"], event["id"], event["slug"]
    with mysql() as connection, connection.cursor() as cursor:
        connection.begin()
        try:
            cursor.execute(
                "INSERT INTO game_interactions (user_id, id, status) VALUES (%s, %s, 'applied')",
                (user_id, interaction_id),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                return
            raise

        cursor.execute("SELECT 1 FROM games WHERE slug=%s AND status='published' FOR SHARE", (slug,))
        game = cursor.fetchone()
        cursor.execute("SELECT 1 FROM users WHERE id=%s FOR SHARE", (user_id,))
        if not game or not cursor.fetchone():
            cursor.execute(
                "UPDATE game_interactions SET status='failed' WHERE user_id=%s AND id=%s",
                (user_id, interaction_id),
            )
        elif event["kind"] == "comment":
            cursor.execute(
                "INSERT INTO game_comments (game_slug, user_id, content, created_at) "
                "VALUES (%s, %s, %s, UTC_TIMESTAMP(6))",
                (slug, user_id, event["content"]),
            )
        elif event["liked"]:
            cursor.execute(
                "INSERT INTO game_likes (game_slug, user_id) VALUES (%s, %s) "
                "ON DUPLICATE KEY UPDATE user_id=game_likes.user_id",
                (slug, user_id),
            )
        else:
            cursor.execute("DELETE FROM game_likes WHERE game_slug=%s AND user_id=%s", (slug, user_id))
        connection.commit()


def consume(channel, delivery, properties, body):
    apply_interaction(json.loads(body))
    channel.basic_ack(delivery.delivery_tag)


def run():
    while True:
        try:
            with game_channel() as channel:
                channel.basic_qos(prefetch_count=1)
                channel.basic_consume(QUEUE, consume)
                logger.info("Consuming %s", QUEUE)
                channel.start_consuming()
        except (pika.exceptions.AMQPError, pymysql.OperationalError, pymysql.InterfaceError, OSError):
            # Closing the channel returns any unacknowledged message to the queue.
            logger.exception("Interaction consumer interrupted; retrying")
            time.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
