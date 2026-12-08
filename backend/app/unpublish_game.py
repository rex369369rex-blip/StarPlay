import argparse

from redis import RedisError

from .middleware.redis.game_metadata import delete_metadata
from .repositories.games import unpublish_game


def main() -> None:
    parser = argparse.ArgumentParser(description="Take a game off the public catalog.")
    parser.add_argument("slug", help="Game ID, for example starport-courier")
    args = parser.parse_args()
    if not unpublish_game(args.slug):
        parser.exit(1, f"Game {args.slug} does not exist.\n")
    try:
        delete_metadata(args.slug)
    except RedisError as error:
        parser.exit(1, f"Game {args.slug} was unpublished in MySQL. Cache deletion failed: {error}\n")
    print(f"Game {args.slug} unpublished and removed from the Feed cache")


if __name__ == "__main__":
    main()
