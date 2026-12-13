"""Contrats PROPOSÉS des neuf agents locaux."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

from ..videoforge.render_journal import MISMATCH
from .bus import Bus, CIRCUIT, canonical, identifier
from .social import (
    Rejection, atomic, json_bytes, owned, quality, read_bytes, sha, write_outbox,
)


class HeadingParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []
        self.name = None

    def handle_starttag(self, tag, attrs):
        if tag == "h3" and self.name is None:
            self.active = True

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "h3" and self.active:
            self.name = " ".join("".join(self.parts).split())
            self.active = False


def previous(charge, stage):
    return charge["accumule"][stage]


def radar(charge, contexte):
    try:
        articles = [
            json.loads(line)
            for line in read_bytes(
                owned(contexte["racine"], charge["articles"])
            ).decode("utf-8-sig").splitlines() if line.strip()
        ]
    except (ValueError, UnicodeError):
        raise Rejection("jsonl_invalide") from None
    for article in articles:
        if isinstance(article, dict) and str(article.get("id")) == charge["post_id"]:
            return {"article": article}
    raise Rejection("article_absent")


def match(charge, contexte):
    article = previous(charge, "RADAR")["article"]
    whitelist = set(charge["whitelist"])
    asins = article.get("asins")
    if not isinstance(asins, list):
        raise Rejection("asin_hors_liste")
    asin = next((value for value in asins if isinstance(value, str)
                 and value.strip() in whitelist), None)
    if asin is None:
        raise Rejection("asin_hors_liste")
    parser = HeadingParser()
    parser.feed(article.get("content") or "")
    parser.close()
    if not parser.name:
        raise Rejection("h3_absent")
    return {"asin": asin.strip(), "product_name": parser.name}


def load_brief(charge, contexte):
    path = owned(contexte["racine"], f"briefs/{charge['post_id']}.json")
    try:
        raw = read_bytes(path)
    except FileNotFoundError:
        raise Rejection("brief_absent") from None
    try:
        brief = json.loads(raw)
    except (ValueError, UnicodeError):
        raise Rejection("brief_invalide") from None
    fields = (
        "post_id", "asin", "product_name", "source_text",
        "hook", "beats", "cta", "disclosure",
    )
    if (
        not isinstance(brief, dict) or "music" in brief
        or any(key not in brief for key in fields)
    ):
        raise Rejection("brief_invalide")
    if any(not isinstance(brief[key], str) or not brief[key].strip()
           for key in ("post_id", "asin", "product_name", "source_text", "disclosure")):
        raise Rejection("brief_invalide")
    if not isinstance(brief["beats"], list) or not brief["beats"]:
        raise Rejection("brief_invalide")
    for item, keys in [
        (brief["hook"], ("text", "voice", "clip")),
        (brief["cta"], ("text", "voice")),
        *((beat, ("text", "voice", "image")) for beat in brief["beats"]),
    ]:
        if not isinstance(item, dict) or any(
            not isinstance(item.get(key), str) or not item[key].strip()
            for key in keys
        ):
            raise Rejection("brief_invalide")
    for relative in [
        brief["hook"]["clip"], *(beat["image"] for beat in brief["beats"]),
    ]:
        path = Path(relative)
        if (
            path.is_absolute() or ".." in path.parts
            or len(path.parts) < 2 or path.parts[0] != "media"
        ):
            raise Rejection("brief_invalide")
    # Une modification après validation reste définitive, même si elle
    # introduit aussi une incohérence avec MATCH.
    if "HOOK" in charge.get("accumule", {}):
        if brief != previous(charge, "HOOK")["brief"]:
            raise Rejection("brief_modifie")
    matched = previous(charge, "MATCH")
    expected = {
        "post_id": charge["post_id"],
        "asin": matched["asin"],
        "product_name": matched["product_name"],
    }
    for field, value in expected.items():
        if brief[field] != value:
            raise Rejection(
                f"brief_incoherent: {field} attendu "
                + json.dumps(value, ensure_ascii=False)
            )
    return {"brief": brief, "brief_sha256": sha(json_bytes(brief))}


def studio(charge, contexte):
    brief = previous(charge, "FORGE")["brief"]
    if load_brief(charge, contexte)["brief"] != brief:
        raise Rejection("brief_modifie")
    media = [
        brief["hook"]["clip"], *(beat["image"] for beat in brief["beats"]),
    ]
    source = owned(contexte["racine"], "briefs")
    hashes = {}
    copies = {}
    for relative in dict.fromkeys(media):
        path = owned(source, relative)
        provenance = owned(source, relative + ".provenance.json")
        try:
            data = read_bytes(path)
            provenance_data = read_bytes(provenance)
        except FileNotFoundError:
            raise Rejection("media_absent") from None
        try:
            metadata = json.loads(provenance_data)
        except ValueError:
            raise Rejection("media_non_autorise") from None
        if not isinstance(metadata, dict) or metadata.get("authorized") is not True:
            raise Rejection("media_non_autorise")
        hashes[relative] = sha(data)
        copies[relative] = data
        copies[relative + ".provenance.json"] = provenance_data
    work = owned(contexte["racine"], f"work/{charge['post_id']}")
    work.mkdir(parents=True, exist_ok=True)
    for relative, data in copies.items():
        atomic(owned(work, relative), data)
    atomic(owned(work, "brief.json"), json_bytes(brief))
    owned(work, "out").mkdir(exist_ok=True)
    return {
        "work": str(work), "media_sha256": hashes,
        "brief_sha256": sha(read_bytes(owned(
            contexte["racine"], f"briefs/{charge['post_id']}.json",
        ))),
    }


def render_reason(work, brief, stderr=None):
    """Diagnostic borné, sans copie du brief ni de sa source."""
    if stderr is not None:
        lines = stderr.decode("utf-8", errors="replace").splitlines()
        reason = next((line.strip() for line in reversed(lines) if line.strip()),
                      "brief_refuse")
    else:
        try:
            report = json.loads(read_bytes(owned(work, "qa-failed.json")))
        except (ValueError, UnicodeError):
            report = {}
        reason = report.get("error") if isinstance(report, dict) else None
        if not reason:
            failures = []

            def collect(value, location=""):
                if isinstance(value, dict):
                    failed = (
                        value.get("passed") is False
                        or value.get("ok") is False
                        or value.get("success") is False
                        or value.get("status") in ("failed", "FAIL", "ECHEC")
                    )
                    if failed:
                        failures.append(str(value.get("name") or location or "qa"))
                    for name, item in value.items():
                        if item is False:
                            failures.append(str(name))
                        elif isinstance(item, (dict, list)):
                            collect(item, str(name))
                elif isinstance(value, list):
                    for item in value:
                        collect(item, location)

            collect(report)
            reason = ", ".join(dict.fromkeys(failures)) or "qa_echec"
    if not isinstance(reason, str):
        reason = "qa_echec"
    reason = " ".join(reason.split())
    source = " ".join(brief.get("source_text", "").split())
    serialized = " ".join(json.dumps(brief, ensure_ascii=False).split())
    if (
        "source_text" in reason
        or (source and source in reason)
        or (serialized and serialized in reason)
    ):
        reason = "diagnostic_masque"
    return reason[:300] or "rendu_refuse"


def render_digest(charge, contexte):
    raw = read_bytes(owned(
        contexte["racine"], f"briefs/{charge['post_id']}.json",
    ))
    if charge.get("rendu_digest_format") == "raw":
        return sha(raw)
    try:
        return sha(json_bytes(json.loads(raw)))
    except (ValueError, UnicodeError):
        return sha(raw)


def remember_render_block(mission, contexte):
    charge = mission["charge"]
    prepared = previous(charge, "STUDIO")
    charge["rendu_digest"] = prepared.get(
        "brief_sha256", sha(json_bytes(previous(charge, "FORGE")["brief"])),
    )
    charge["rendu_digest_format"] = (
        "raw" if "brief_sha256" in prepared else "canonical"
    )
    contexte["bus"].update_charge(mission["id"], charge)


def archive_rejected(work):
    """Renommage relatif à un descripteur, sous le verrou du circuit."""
    import stat

    descriptor = os.open(work, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        metadata = os.stat("out", dir_fd=descriptor, follow_symlinks=False)
        if not stat.S_ISDIR(metadata.st_mode):
            raise Rejection("chemin_interdit")
        number = 1
        while True:
            destination = f"out.rejete-{number}"
            try:
                os.stat(destination, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                break
            number += 1
        os.rename(
            "out", destination,
            src_dir_fd=descriptor, dst_dir_fd=descriptor,
        )
        os.mkdir("out", dir_fd=descriptor)
    finally:
        os.close(descriptor)


def prepare_corrected_render(charge, contexte):
    refreshed = dict(charge)
    accumulated = dict(charge["accumule"])
    accumulated.pop("HOOK", None)
    accumulated.pop("FORGE", None)
    refreshed["accumule"] = accumulated
    validated = load_brief(refreshed, contexte)
    accumulated["HOOK"] = validated
    accumulated["FORGE"] = validated
    accumulated["STUDIO"] = studio(refreshed, contexte)
    archive_rejected(Path(accumulated["STUDIO"]["work"]))
    charge.update(refreshed)
    charge.pop("rendu_digest", None)
    charge.pop("rendu_digest_format", None)
    contexte["bus"].update_charge(contexte["mission_id"], charge)


def render(command, contexte):
    process = subprocess.Popen(
        command, start_new_session=True,
        cwd=Path(__file__).resolve().parents[2],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        _, stderr = process.communicate(timeout=contexte.get("timeout_s", 900))
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        # Attendre aussi les descendants si le parent termine immédiatement.
        import time
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            process.poll()
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        raise
    if process.returncode:
        raise subprocess.CalledProcessError(
            process.returncode, command, stderr=stderr,
        )


RENDER_INTEGRITY_REFUSALS = {
    MISMATCH, "sha256_incoherent", "manifeste_modifie", "manifeste_invalide",
    "video_absente", "storyboard_swarm_metadata_missing",
    "asin_manifeste_incoherent", "qa_echec", "dimensions_invalides",
    "storyboard_cache_integrity", "Existing output integrity failure",
    "Uncommitted video present; manual recovery required",
}
RENDER_CORRECTION = "rendu_a_corriger: "


def integrity_block(reason):
    return bool(reason and reason.startswith(RENDER_CORRECTION)
                and reason[len(RENDER_CORRECTION):] in RENDER_INTEGRITY_REFUSALS)


def reusable_render(root, post_id):
    try:
        return quality(root, post_id)
    except Rejection as error:
        if str(error) in RENDER_INTEGRITY_REFUSALS:
            raise Rejection(RENDER_CORRECTION + str(error)) from None
        raise


def rejected_render_present(output, reason):
    if integrity_block(reason) and reason != RENDER_CORRECTION + "qa_echec":
        return any(os.path.lexists(output / name) for name in ("manifest.json", "video.mp4"))
    return output.exists()


def videoforge(charge, contexte):
    if "rendu_digest" in charge:
        if render_digest(charge, contexte) == charge["rendu_digest"]:
            output = owned(
                contexte["racine"], f"work/{charge['post_id']}/out",
            )
            reason = contexte["blocked_reason"]
            if rejected_render_present(output, reason) and not integrity_block(reason):
                raise Rejection(contexte["blocked_reason"])
            charge.pop("rendu_digest", None)
            charge.pop("rendu_digest_format", None)
            contexte["bus"].update_charge(contexte["mission_id"], charge)
            output.mkdir(exist_ok=True)
        else:
            prepare_corrected_render(charge, contexte)
    root = contexte["racine"]
    post_id = charge["post_id"]
    brief_path = owned(root, f"work/{post_id}/brief.json")
    # Vérifier que l'entrée correspond toujours au brief validé.
    validated = previous(charge, "FORGE")["brief"]
    if load_brief(charge, contexte)["brief"] != validated:
        raise Rejection("brief_modifie")
    work = owned(root, f"work/{post_id}/out")
    try:
        staged = json.loads(read_bytes(brief_path))
    except (OSError, ValueError, UnicodeError):
        raise Rejection("brief_modifie") from None
    if staged != validated:
        raise Rejection("brief_modifie")
    for relative, digest in previous(charge, "STUDIO")["media_sha256"].items():
        path = owned(brief_path.parent, relative)
        provenance = owned(brief_path.parent, relative + ".provenance.json")
        try:
            authorized = json.loads(read_bytes(provenance))
            if (
                sha(read_bytes(path)) != digest
                or not isinstance(authorized, dict)
                or authorized.get("authorized") is not True
            ):
                raise Rejection("media_non_autorise")
        except (OSError, ValueError, UnicodeError):
            raise Rejection("media_non_autorise") from None
    command = contexte.get("render_command") or [
        sys.executable, "-m", "twpipe.videoforge.short",
        "{brief}", "{work}", "--execute",
    ]
    if (
        not isinstance(command, list) or not command
        or any(not isinstance(arg, str) or not arg for arg in command)
    ):
        raise Rejection("commande_invalide")
    command = [
        arg.replace("{brief}", str(brief_path)).replace("{work}", str(work))
        for arg in command
    ]
    if contexte.get("threads") is not None:
        command.extend(["--threads", str(contexte["threads"])])
    # Tout lien dans out interdit le rendu, même sans manifeste.
    for path in work.rglob("*"):
        owned(work, str(path.relative_to(work)))
    failed_path = owned(work, "qa-failed.json")
    try:
        read_bytes(failed_path)
    except FileNotFoundError:
        pass
    else:
        raise Rejection("rendu_a_corriger: " + render_reason(work, validated))
    manifest_path = owned(work, "manifest.json")
    try:
        read_bytes(manifest_path)
    except FileNotFoundError:
        pass
    else:
        # Un rendu invalide exige une intervention humaine.
        manifest, raw, video = reusable_render(root, post_id)
        return {
            "executed": False, "command": command, "reused": True,
            "manifest_sha256": sha(raw),
        }
    if contexte.get("dry_run"):
        return {"executed": False, "command": command}
    try:
        render(command, contexte)
    except subprocess.CalledProcessError as error:
        if error.returncode == 2:
            reason = render_reason(work, validated, error.stderr or b"")
        else:
            try:
                read_bytes(failed_path)
            except FileNotFoundError:
                raise error
            reason = render_reason(work, validated)
        raise Rejection("rendu_a_corriger: " + reason) from None
    except subprocess.TimeoutExpired:
        try:
            read_bytes(failed_path)
        except FileNotFoundError:
            try:
                read_bytes(manifest_path)
            except FileNotFoundError:
                pass
            else:
                reusable_render(root, post_id)
        else:
            raise Rejection(
                "rendu_a_corriger: " + render_reason(work, validated),
            ) from None
        raise
    return {"executed": True, "command": command, "reused": False}


def quality_gate(charge, contexte):
    manifest, raw, video = quality(contexte["racine"], charge["post_id"])
    return {"manifest_sha256": sha(raw), "video_sha256": sha(video)}


def social(charge, contexte):
    gate = previous(charge, "QUALITY_GATE")
    if integrity_block(contexte.get("blocked_reason")):
        # Revalidate a repaired pair before binding the outbox to its manifest.
        gate = quality_gate(charge, contexte)
    return write_outbox(
        contexte["racine"], charge["post_id"], previous(charge, "FORGE")["brief"],
        manifest_sha256=gate["manifest_sha256"],
    )


def pulse(charge, contexte):
    # Résultat indépendant du fichier pour éviter une empreinte autoréférente.
    return {"post_id": charge["post_id"], "mesures": "UNKNOWN"}


def write_pulse(charge, contexte):
    from datetime import datetime
    rows = [
        row for row in contexte["bus"].rows()
        if row["post_id"] == charge["post_id"]
    ]
    stages = {}
    for row in rows:
        try:
            duration = (
                datetime.fromisoformat(row["maj_le"])
                - datetime.fromisoformat(row["cree_le"])
            ).total_seconds()
        except (ValueError, TypeError):
            duration = None
        stages[row["cible"]] = {
            "statut": row["statut"], "duree_seconds": duration,
            "resultat_sha256": (
                sha(canonical(row["resultat"]).encode())
                if row["resultat"] is not None else None
            ),
        }
    report = {
        "post_id": charge["post_id"], "etapes": stages,
        "vues": None, "clics": None, "ventes": None, "mesures": "UNKNOWN",
        "notice": "États finaux ; durées depuis création, attente incluse.",
    }
    atomic(
        owned(contexte["racine"], f"pulse/{charge['post_id']}.json"),
        json_bytes(report),
    )
    return {"pulse_sha256": sha(json_bytes(report))}


AGENTS = dict(zip(CIRCUIT, (
    radar, match, load_brief, load_brief, studio, videoforge,
    quality_gate, social, pulse,
)))


def init(root):
    root = Path(root).absolute()
    owned(root, ".")
    root.mkdir(parents=True, exist_ok=True)
    for directory in ("briefs", "work", "outbox", "pulse"):
        owned(root, directory).mkdir(exist_ok=True)
    bus = Bus(owned(root, "missions.db"))
    bus.close()
    return root


def enqueue(root, articles, whitelist, post_ids):
    root = init(root)
    article_path = owned(root, articles)
    whitelist_path = owned(root, whitelist)
    import re
    values = [
        line.strip() for line in read_bytes(whitelist_path).decode("utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if any(not re.fullmatch(r"[A-Z0-9]{10}", value) for value in values):
        raise ValueError("asin_invalide")
    bus = Bus(owned(root, "missions.db"))
    try:
        results = []
        conflicts = []
        for post_id in post_ids:
            post_id = identifier(post_id)
            try:
                mission_id = bus.dispatch(post_id, "RADAR", {
                    "post_id": post_id, "racine": str(root),
                    "articles": str(article_path.relative_to(root)),
                    "whitelist": sorted(set(values)),
                })
            except ValueError as error:
                if str(error) != "post_id_deja_engage":
                    raise
                conflicts.append(post_id)
                print(json.dumps({
                    "post_id": post_id, "raison": str(error),
                }, ensure_ascii=False))
            else:
                results.append(mission_id)
                print(json.dumps({
                    "post_id": post_id, "mission_id": mission_id,
                    "statut": "engage",
                }, ensure_ascii=False))
        if conflicts:
            raise ValueError("post_id_deja_engage")
        return results
    finally:
        bus.close()


def summaries(rows):
    """Une synthèse par article, en conservant les raisons de blocage."""
    grouped = {}
    for row in rows:
        grouped.setdefault(row["post_id"], []).append(row)
    result = []
    for post_id, missions in grouped.items():
        unfinished = [row for row in missions if row["statut"] != "TERMINE"]
        candidates = unfinished or missions
        current = min(
            candidates,
            key=lambda row: (CIRCUIT.index(row["cible"]), row["id"]),
        ) if unfinished else max(
            candidates,
            key=lambda row: (CIRCUIT.index(row["cible"]), row["id"]),
        )
        result.append({
            "post_id": post_id,
            "etape_courante": current["cible"],
            "statut": current["statut"],
            "raison": current["erreur"],
        })
    return result


def run_once(root, *, dry_run=False, max_missions=None,
             render_command=None, timeout_s=900, threads=None):
    import errno
    import fcntl
    import os
    import stat

    root = Path(root).absolute()
    owned(root, ".")
    if dry_run or max_missions == 0:
        return _run_once(
            root, dry_run=dry_run, max_missions=max_missions,
            render_command=render_command, timeout_s=timeout_s,
            threads=threads,
        )
    lock_path = owned(root, ".swarm.lock")
    flags = os.O_RDONLY if dry_run else os.O_RDWR | os.O_CREAT
    try:
        descriptor = os.open(lock_path, flags | os.O_NOFOLLOW, 0o600)
    except FileNotFoundError:
        if dry_run:
            return _run_once(
                root, dry_run=True, max_missions=max_missions,
                render_command=render_command, timeout_s=timeout_s,
                threads=threads,
            )
        raise
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise Rejection("chemin_interdit")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EAGAIN, errno.EACCES):
                raise
            print(json.dumps({"raison": "deja_en_cours"}, ensure_ascii=False))
            return None
        return _run_once(
            root, dry_run=dry_run, max_missions=max_missions,
            render_command=render_command, timeout_s=timeout_s, threads=threads,
        )
    finally:
        os.close(descriptor)


def _preview(root, *, max_missions, render_command, timeout_s, threads):
    """Simulation isolée ; aucune ouverture SQLite inscriptible de la source."""
    import shutil
    import sqlite3
    import tempfile

    root = Path(root).absolute()
    owned(root, ".")
    database = owned(root, "missions.db")
    if not database.is_file():
        raise ValueError("base_absente")
    # Refuser les liens avant toute copie, y compris les liens de dossiers.
    for path in root.rglob("*"):
        owned(root, str(path.relative_to(root)))

    with tempfile.TemporaryDirectory(prefix="twpipe-preview-") as temporary:
        sandbox = Path(temporary) / "racine"
        shutil.copytree(
            root, sandbox,
            ignore=lambda directory, names: (
                [name for name in names if name in (
                    "missions.db", "missions.db-wal",
                    "missions.db-shm", "missions.db-journal",
                )] if Path(directory) == root else []
            ),
        )
        source = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        try:
            destination = sqlite3.connect(sandbox / "missions.db")
            try:
                source.backup(destination)
            finally:
                destination.close()
        finally:
            source.close()
        plan = []
        count = _run_once(
            sandbox, dry_run=True, max_missions=max_missions,
            render_command=render_command, timeout_s=timeout_s,
            threads=threads, _plan=plan,
        )
        bus = Bus(sandbox / "missions.db")
        try:
            summary = summaries(bus.rows())
        finally:
            bus.close()

        def restore_paths(value):
            if isinstance(value, str):
                return value.replace(str(sandbox), str(root))
            if isinstance(value, list):
                return [restore_paths(item) for item in value]
            if isinstance(value, dict):
                return {key: restore_paths(item) for key, item in value.items()}
            return value

        print(json.dumps(restore_paths({
            "dry_run": True,
            "missions_simulees": count,
            "plan": plan,
            "synthese": summary,
            "limite": (
                "Simulation arrêtée après VIDEOFORGE pour chaque article ; "
                "QUALITY_GATE, SOCIAL et PULSE dépendent du rendu réel."
            ),
        }), ensure_ascii=False))
        return count


def _run_once(root, *, dry_run=False, max_missions=None,
              render_command=None, timeout_s=900, threads=None, _plan=None):
    if max_missions is not None and (
        isinstance(max_missions, bool) or not isinstance(max_missions, int)
        or max_missions < 0
    ):
        raise ValueError("max_missions_invalide")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not 0 < timeout_s < float("inf"):
        raise ValueError("timeout_invalide")
    if threads is not None and (
        isinstance(threads, bool) or not isinstance(threads, int) or threads < 1
    ):
        raise ValueError("threads_invalides")
    if max_missions == 0:
        return 0
    if dry_run and _plan is None:
        return _preview(
            root, max_missions=max_missions, render_command=render_command,
            timeout_s=timeout_s, threads=threads,
        )
    root = init(root)
    bus = Bus(owned(root, "missions.db"))
    count = 0
    try:
        # Appelé sous flock ; le preview travaille sur une copie privée.
        bus.recover_stale(0)
        processed = set()
        context = {
            "racine": root, "bus": bus, "dry_run": dry_run,
            "render_command": render_command, "timeout_s": timeout_s,
            "threads": threads,
        }
        while max_missions is None or count < max_missions:
            candidates = [
                row for row in bus.rows()
                if row["id"] not in processed
                and row["statut"] in ("EN_ATTENTE", "BLOQUE")
                and row["tentatives"] < 3
            ]
            if not candidates:
                break
            candidate = min(candidates, key=lambda row: (
                CIRCUIT.index(row["cible"]), row["cree_le"], row["id"],
            ))
            context["blocked_reason"] = candidate["erreur"]
            if (
                candidate["statut"] == "BLOQUE"
                and candidate["cible"] == "VIDEOFORGE"
                and (candidate["erreur"] or "").startswith("rendu_a_corriger:")
            ):
                charge = candidate["charge"]
                if "rendu_digest" not in charge:
                    remember_render_block(candidate, context)
                try:
                    unchanged = render_digest(charge, context) == charge["rendu_digest"]
                except FileNotFoundError:
                    unchanged = True
                output = owned(root, f"work/{charge['post_id']}/out")
                reason = context["blocked_reason"]
                if unchanged and rejected_render_present(output, reason):
                    if not integrity_block(reason):
                        processed.add(candidate["id"])
                        continue
                    try:
                        quality(root, charge["post_id"])
                    except Rejection:
                        processed.add(candidate["id"])
                        continue
            if candidate["statut"] == "BLOQUE":
                bus.retry_blocked(candidate["id"])
            mission = bus.claim(candidate["cible"], excluded=processed)
            if mission is None:
                break
            processed.add(mission["id"])
            count += 1
            entry = {
                "post_id": mission["post_id"], "etape": mission["cible"],
            }
            if _plan is not None:
                _plan.append(entry)
            context["mission_id"] = mission["id"]
            try:
                result = AGENTS[mission["cible"]](mission["charge"], context)
            except Rejection as error:
                reason = str(error)
                if reason in RENDER_INTEGRITY_REFUSALS:
                    reason = RENDER_CORRECTION + reason
                if reason.split(":", 1)[0] in (
                    "brief_absent", "brief_invalide", "media_absent",
                    "brief_incoherent", "media_non_autorise",
                    "rendu_a_corriger",
                ):
                    if (
                        mission["cible"] == "VIDEOFORGE"
                        and reason.startswith("rendu_a_corriger:")
                    ):
                        remember_render_block(mission, context)
                    bus.block(mission["id"], reason)
                else:
                    bus.fail_definitif(mission["id"], reason)
            except Exception as error:
                # Ne pas persister les messages arbitraires pouvant contenir un secret.
                bus.fail(mission["id"], type(error).__name__)
            else:
                finalize = (
                    lambda: write_pulse(mission["charge"], context)
                ) if mission["cible"] == "PULSE" else None
                bus.complete(
                    mission["id"], result,
                    advance=not (dry_run and mission["cible"] == "VIDEOFORGE"),
                    finalize=finalize,
                )
                if _plan is not None:
                    entry["resultat"] = result
            if _plan is not None:
                final = bus.get(mission["id"])
                entry.update(statut=final["statut"], raison=final["erreur"])
        return count
    finally:
        bus.close()
