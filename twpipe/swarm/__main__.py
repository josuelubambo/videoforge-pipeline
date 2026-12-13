"""CLI locale, sans service ni publication."""
import argparse
import json

from .agents import enqueue, init, run_once, summaries
from .bus import Bus
from .social import owned


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "enqueue", "run-once", "status"):
        command = commands.add_parser(name)
        command.add_argument("racine")
        if name == "enqueue":
            command.add_argument("--articles", required=True)
            command.add_argument("--whitelist", required=True)
            command.add_argument("--post-id", action="append", required=True)
        if name == "run-once":
            command.add_argument("--dry-run", action="store_true")
            command.add_argument("--max-missions", type=int)
            command.add_argument(
                "--render-command",
                help='Liste JSON ; jetons {brief} et {work}.',
            )
            command.add_argument("--timeout-s", type=float, default=900)
            command.add_argument("--threads", type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            init(args.racine)
        elif args.command == "enqueue":
            try:
                enqueue(args.racine, args.articles, args.whitelist, args.post_id)
            except ValueError as error:
                if str(error) != "post_id_deja_engage":
                    raise
                return 2
        elif args.command == "run-once":
            command = (
                json.loads(args.render_command)
                if args.render_command is not None else None
            )
            if command is not None and (
                not isinstance(command, list) or not command
                or any(not isinstance(arg, str) or not arg for arg in command)
            ):
                parser.error("commande_invalide")
            count = run_once(
                args.racine, dry_run=args.dry_run,
                max_missions=args.max_missions, render_command=command,
                timeout_s=args.timeout_s, threads=args.threads,
            )
            if count is None:
                return 0
            if args.max_missions == 0:
                print(json.dumps({"missions_executees": 0}))
                return 0
            if not args.dry_run:
                bus = Bus(owned(init(args.racine), "missions.db"))
                try:
                    print(json.dumps({
                        "dry_run": False,
                        "missions_executees": count,
                        "synthese": summaries(bus.rows()),
                    }, ensure_ascii=False))
                finally:
                    bus.close()
        else:
            root = init(args.racine)
            bus = Bus(owned(root, "missions.db"))
            try:
                print("post_id\tetape\tstatut\ttentatives\terreur")
                rows = bus.rows()
                for row in rows:
                    print("\t".join("" if row[key] is None else str(row[key]) for key in (
                        "post_id", "cible", "statut", "tentatives", "erreur",
                    )))
                print(json.dumps({"synthese": summaries(rows)}, ensure_ascii=False))
            finally:
                bus.close()
    except (ValueError, OSError):
        parser.error("arguments_ou_fichiers_invalides")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
