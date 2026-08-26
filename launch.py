#!/usr/bin/env python3
"""
SERVER55 - Lanceur universel
Permet de démarrer le serveur ou le client en une seule commande.
"""
import argparse
import subprocess
import sys
import os

ROOT = os.path.dirname(os.path.abspath(__file__))


def main():
    parser = argparse.ArgumentParser(
        prog="SERVER55",
        description="Lanceur rapide pour le serveur et les clients.",
    )
    parser.add_argument(
        "mode",
        choices=["server", "client"],
        help="Mode de lancement : server ou client",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Adresse du serveur (client) ou interface d'écoute (server)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5555,
        help="Port du serveur",
    )
    parser.add_argument(
        "--username",
        default="",
        help="Nom d'utilisateur pour le client",
    )
    parser.add_argument(
        "--room",
        default="default",
        help="Salon de discussion",
    )
    parser.add_argument(
        "--share-screen",
        action="store_true",
        help="Activer le partage d'écran dès le lancement",
    )
    parser.add_argument(
        "--no-ui",
        action="store_true",
        help="Client sans interface graphique (mode console)",
    )

    args = parser.parse_args()

    env = os.environ.copy()
    env["SERVER55_HOST"] = args.host
    env["SERVER55_PORT"] = str(args.port)
    env["SERVER55_ROOM"] = args.room

    if args.mode == "server":
        cmd = [
            sys.executable,
            os.path.join(ROOT, "server.py"),
            "--host", args.host,
            "--port", str(args.port),
        ]
    else:
        cmd = [
            sys.executable,
            os.path.join(ROOT, "client.py"),
            "--host", args.host,
            "--port", str(args.port),
            "--room", args.room,
        ]
        if args.username:
            cmd += ["--username", args.username]
        if args.share_screen:
            cmd += ["--share-screen"]
        if args.no_ui:
            cmd += ["--no-ui"]

    try:
        subprocess.run(cmd, env=env)
    except KeyboardInterrupt:
        print("\nArrêt demandé.")
        sys.exit(0)


if __name__ == "__main__":
    main()
