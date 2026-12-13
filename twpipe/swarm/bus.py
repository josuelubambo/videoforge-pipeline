"""Bus SQLite transactionnel à trois tentatives."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

CIRCUIT = (
    "RADAR", "MATCH", "HOOK", "FORGE", "STUDIO", "VIDEOFORGE",
    "QUALITY_GATE", "SOCIAL", "PULSE",
)


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    )


def now():
    return datetime.now(timezone.utc).isoformat()


def identifier(post_id):
    import re
    value = str(post_id)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("post_id_invalide")
    return value


class Bus:
    def __init__(self, path):
        self.connection = sqlite3.connect(str(path), timeout=5)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA busy_timeout=5000")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS missions (
                id INTEGER PRIMARY KEY,
                post_id TEXT NOT NULL,
                cible TEXT NOT NULL,
                statut TEXT NOT NULL CHECK (
                    statut IN ('EN_ATTENTE','EN_COURS','TERMINE','ECHEC','BLOQUE')
                ),
                cle TEXT NOT NULL UNIQUE,
                charge TEXT NOT NULL,
                resultat TEXT,
                tentatives INTEGER NOT NULL DEFAULT 0,
                erreur TEXT,
                cree_le TEXT NOT NULL,
                maj_le TEXT NOT NULL,
                parent_id INTEGER REFERENCES missions(id)
            );
            CREATE INDEX IF NOT EXISTS missions_attente
                ON missions(cible,statut,cree_le,id);
        """)

        # Migration des bases existantes, sans perdre les clés ni les parents.
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            schema = self.connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='missions'"
            ).fetchone()["sql"]
            if "'BLOQUE'" not in schema:
                self.connection.execute("""
                    CREATE TABLE missions_migration (
                        id INTEGER PRIMARY KEY,
                        post_id TEXT NOT NULL,
                        cible TEXT NOT NULL,
                        statut TEXT NOT NULL CHECK (
                            statut IN ('EN_ATTENTE','EN_COURS','TERMINE','ECHEC','BLOQUE')
                        ),
                        cle TEXT NOT NULL UNIQUE,
                        charge TEXT NOT NULL,
                        resultat TEXT,
                        tentatives INTEGER NOT NULL DEFAULT 0,
                        erreur TEXT,
                        cree_le TEXT NOT NULL,
                        maj_le TEXT NOT NULL,
                        parent_id INTEGER REFERENCES missions(id)
                    )
                """)
                self.connection.execute(
                    "INSERT INTO missions_migration SELECT * FROM missions"
                )
                self.connection.execute("DROP TABLE missions")
                self.connection.execute(
                    "ALTER TABLE missions_migration RENAME TO missions"
                )
                self.connection.execute("""
                    CREATE INDEX missions_attente
                    ON missions(cible,statut,cree_le,id)
                """)
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            self.connection.close()
            raise

    def close(self):
        self.connection.close()

    def _row(self, row):
        if row is None:
            return None
        result = dict(row)
        for name in ("charge", "resultat"):
            if result[name] is not None:
                result[name] = json.loads(result[name])
        return result

    def get(self, mission_id):
        return self._row(self.connection.execute(
            "SELECT * FROM missions WHERE id=?", (mission_id,),
        ).fetchone())

    def rows(self):
        return [
            self._row(row) for row in self.connection.execute(
                "SELECT * FROM missions ORDER BY cree_le,id"
            )
        ]

    def _dispatch(self, post_id, cible, charge, parent_id=None):
        post_id = identifier(post_id)
        if cible in ("SYSTEM", "SENTINEL") or cible not in CIRCUIT:
            raise ValueError("cible_interdite")
        encoded = canonical(charge)
        if cible == "RADAR":
            existing = self.connection.execute(
                "SELECT id,charge FROM missions WHERE post_id=? AND cible='RADAR'",
                (post_id,),
            ).fetchone()
            if existing is not None:
                if existing["charge"] != encoded:
                    raise ValueError("post_id_deja_engage")
                return existing["id"]
        key = hashlib.sha256(
            (post_id + "\n" + cible + "\n" + encoded).encode("utf-8")
        ).hexdigest()
        timestamp = now()
        self.connection.execute("""
            INSERT OR IGNORE INTO missions
                (post_id,cible,statut,cle,charge,cree_le,maj_le,parent_id)
            VALUES (?,?,'EN_ATTENTE',?,?,?,?,?)
        """, (post_id, cible, key, encoded, timestamp, timestamp, parent_id))
        return self.connection.execute(
            "SELECT id FROM missions WHERE cle=?", (key,),
        ).fetchone()["id"]

    def dispatch(self, post_id, cible, charge, parent_id=None):
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            result = self._dispatch(post_id, cible, charge, parent_id)
            self.connection.commit()
            return result
        except BaseException:
            self.connection.rollback()
            raise

    def claim(self, cible, excluded=()):
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            excluded = tuple(excluded)
            placeholders = ",".join("?" for _ in excluded) or "NULL"
            exclusion = (
                f" AND id NOT IN ({placeholders})" if excluded else ""
            )
            row = self.connection.execute("""
                SELECT id FROM missions
                WHERE cible=? AND statut='EN_ATTENTE' AND tentatives<3
            """ + exclusion + " ORDER BY cree_le,id LIMIT 1",
                (cible, *excluded),
            ).fetchone()
            if row is None:
                self.connection.commit()
                return None
            updated = self.connection.execute("""
                UPDATE missions SET statut='EN_COURS',
                    tentatives=tentatives+1,maj_le=?
                WHERE id=? AND statut='EN_ATTENTE' AND tentatives<3
            """, (now(), row["id"]))
            if updated.rowcount != 1:
                self.connection.rollback()
                return None
            result = self.get(row["id"])
            self.connection.commit()
            return result
        except BaseException:
            self.connection.rollback()
            raise

    def complete(self, mission_id, resultat, *, advance=True, finalize=None):
        encoded = canonical(resultat)
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            row = self.get(mission_id)
            if row is None:
                raise ValueError("mission_absente")
            if row["statut"] == "TERMINE":
                self.connection.commit()
                return
            if row["statut"] != "EN_COURS":
                raise ValueError("mission_non_active")
            updated = self.connection.execute("""
                UPDATE missions SET statut='TERMINE',resultat=?,erreur=NULL,
                    maj_le=? WHERE id=? AND statut='EN_COURS'
            """, (encoded, now(), mission_id))
            if updated.rowcount != 1:
                raise ValueError("mission_non_active")
            index = CIRCUIT.index(row["cible"])
            if advance and index + 1 < len(CIRCUIT):
                charge = dict(row["charge"])
                accumulated = dict(charge.get("accumule", {}))
                accumulated[row["cible"]] = resultat
                charge.update(
                    post_id=row["post_id"], etape_precedente=row["cible"],
                    resultat_precedent=resultat, accumule=accumulated,
                )
                self._dispatch(
                    row["post_id"], CIRCUIT[index + 1], charge, mission_id,
                )
            if finalize is not None:
                finalize()
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise

    def fail(self, mission_id, erreur, *, definitive=False):
        with self.connection:
            self.connection.execute("""
                UPDATE missions SET
                    statut=CASE WHEN ? OR tentatives>=3
                        THEN 'ECHEC' ELSE 'EN_ATTENTE' END,
                    erreur=?,maj_le=?
                WHERE id=? AND statut='EN_COURS'
            """, (bool(definitive), str(erreur), now(), mission_id))

    def block(self, mission_id, erreur):
        with self.connection:
            self.connection.execute("""
                UPDATE missions SET statut='BLOQUE',erreur=?,
                    tentatives=MAX(0,tentatives-1),maj_le=?
                WHERE id=? AND statut='EN_COURS'
            """, (str(erreur), now(), mission_id))

    def update_charge(self, mission_id, charge):
        with self.connection:
            self.connection.execute(
                "UPDATE missions SET charge=?,maj_le=? WHERE id=?",
                (canonical(charge), now(), mission_id),
            )

    def retry_blocked(self, mission_id):
        # Réactivation uniquement au moment de traiter cette mission.
        with self.connection:
            return self.connection.execute("""
                UPDATE missions SET statut='EN_ATTENTE',erreur=NULL,maj_le=?
                WHERE id=? AND statut='BLOQUE' AND tentatives<3
            """, (now(), mission_id)).rowcount

    def fail_definitif(self, mission_id, erreur):
        self.fail(mission_id, erreur, definitive=True)

    def recover_stale(self, max_age_s):
        if max_age_s < 0:
            raise ValueError("age_invalide")
        recovered = 0
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            current = datetime.now(timezone.utc)
            for row in self.connection.execute(
                "SELECT * FROM missions WHERE statut='EN_COURS'"
            ).fetchall():
                age = (current - datetime.fromisoformat(row["maj_le"])).total_seconds()
                if age >= max_age_s:
                    exhausted = row["tentatives"] >= 3
                    updated = self.connection.execute("""
                        UPDATE missions SET statut=?,erreur=?,maj_le=?
                        WHERE id=? AND statut='EN_COURS' AND maj_le=?
                    """, (
                        "ECHEC" if exhausted else "EN_ATTENTE",
                        "stale_max_tentatives" if exhausted else "stale_recovered",
                        now(), row["id"], row["maj_le"],
                    ))
                    recovered += updated.rowcount
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise
        return recovered
