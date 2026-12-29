"""Base Postgres : snapshots marché historiques + alertes + état partagé.

On stocke des snapshots périodiques pour calculer les variations dans le temps
(pic d'OI, volume anormal) que l'API Hyperliquid ne donne pas directement.

Contexte serverless (Vercel) : chaque requête HTTP peut tomber sur une instance
fraîche. La base est donc la SEULE mémoire partagée entre le cron de collecte et
les requêtes API — d'où la table `kv` (dernier snapshot marché, scores de
confluence, horodatage de maintenance) qui remplace les caches en mémoire.

Contrainte de perf : chaque requête part sur le réseau (~10-40 ms). Les lectures
d'historique sont donc groupées en quelques requêtes globales (cf. HistoryContext)
plutôt qu'une poignée de requêtes par coin.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Generator, Iterable

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import config

_local = threading.local()


def _get_conn() -> psycopg.Connection:
    conn = getattr(_local, "conn", None)
    if conn is not None and not conn.closed:
        return conn
    conn = psycopg.connect(
        config.DATABASE_URL,
        row_factory=dict_row,
        autocommit=False,
        connect_timeout=10,
    )
    _local.conn = conn
    return conn


@contextmanager
def get_conn() -> Generator[psycopg.Connection, None, None]:
    conn = _get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            # Connexion morte (cold start / pooler qui a coupé) : on la jette
            # pour que la prochaine tentative en rouvre une propre.
            try:
                conn.close()
            finally:
                _local.conn = None
        raise


def init_db() -> None:
    """Crée le schéma si absent. Idempotent — appelé au démarrage et par le cron."""
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshots (
                id BIGSERIAL PRIMARY KEY,
                coin TEXT NOT NULL,
                ts BIGINT NOT NULL,
                mark_px DOUBLE PRECISION NOT NULL,
                funding DOUBLE PRECISION NOT NULL,
                open_interest DOUBLE PRECISION NOT NULL,
                day_ntl_vlm DOUBLE PRECISION NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_snap_coin_ts ON snapshots(coin, ts)")
        # Le downsampling et les purges balayent par ts sans filtre de coin.
        conn.execute("CREATE INDEX IF NOT EXISTS idx_snap_ts ON snapshots(ts)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id BIGSERIAL PRIMARY KEY,
                coin TEXT NOT NULL,
                ts BIGINT NOT NULL,
                criterion TEXT NOT NULL,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                acknowledged INTEGER NOT NULL DEFAULT 0,
                resolved_ts BIGINT,
                active INTEGER NOT NULL DEFAULT 1,
                score DOUBLE PRECISION,
                direction TEXT
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(ts)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_alerts_coin_crit ON alerts(coin, criterion, active, ts)"
        )
        # Au plus UNE alerte active par (coin, criterion) — la contrainte
        # anti-spam du moteur d'alertes, imposée en base plutôt qu'en Python :
        # deux invocations cron concurrentes ne peuvent plus doubler l'alerte.
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_active_uniq "
            "ON alerts(coin, criterion) WHERE active = 1"
        )

        # Bases créées avant l'ajout de ces colonnes
        for ddl in (
            "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS resolved_ts BIGINT",
            "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS active INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS score DOUBLE PRECISION",
            "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS direction TEXT",
        ):
            conn.execute(ddl)

        # État partagé entre invocations serverless (ex-caches mémoire)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kv (
                key TEXT PRIMARY KEY,
                ts BIGINT NOT NULL,
                value JSONB NOT NULL
            )
            """
        )

        # Historique des métriques globales pour sparklines
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS global_metrics_history (
                id BIGSERIAL PRIMARY KEY,
                ts BIGINT NOT NULL,
                metric TEXT NOT NULL,
                value DOUBLE PRECISION NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gmh_metric_ts ON global_metrics_history(metric, ts)"
        )

        # Variation sur 24 h de chaque crypto (cf. breadth.py) : une ligne par
        # date, {crypto: centièmes de pour cent}.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS breadth_history (ts BIGINT PRIMARY KEY, changes JSONB NOT NULL)"
        )

        # Open interest, volume et funding de chaque crypto (cf. by_coin.py).
        conn.execute(
            "CREATE TABLE IF NOT EXISTS by_coin_history (ts BIGINT PRIMARY KEY, "
            "oi JSONB NOT NULL DEFAULT '{}'::jsonb, vol JSONB NOT NULL DEFAULT '{}'::jsonb, "
            "funding JSONB NOT NULL DEFAULT '{}'::jsonb)"
        )

        # Photo quotidienne du haut du leaderboard. Sert à mesurer la
        # persistance des performances (un top trader le reste-t-il ?), ce qui
        # exige un historique qu'aucune API ne fournit : on l'accumule.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leaderboard_snapshots (
                day DATE NOT NULL,
                address TEXT NOT NULL,
                account_value DOUBLE PRECISION NOT NULL,
                pnl_week DOUBLE PRECISION NOT NULL,
                pnl_month DOUBLE PRECISION NOT NULL,
                pnl_all DOUBLE PRECISION NOT NULL,
                roi_month DOUBLE PRECISION NOT NULL,
                vlm_month DOUBLE PRECISION NOT NULL,
                profile TEXT NOT NULL,
                PRIMARY KEY (day, address)
            )
            """
        )

        # Ce qui s'est passé après chaque alerte (cf. track_record.py).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_outcomes (
                alert_id BIGINT PRIMARY KEY,
                coin TEXT NOT NULL,
                ts BIGINT NOT NULL,
                criterion TEXT NOT NULL,
                severity TEXT NOT NULL,
                sign SMALLINT NOT NULL,
                px0 DOUBLE PRECISION,
                ret_1h DOUBLE PRECISION,
                ret_4h DOUBLE PRECISION,
                ret_24h DOUBLE PRECISION,
                btc_1h DOUBLE PRECISION,
                btc_4h DOUBLE PRECISION,
                btc_24h DOUBLE PRECISION,
                complete BOOLEAN NOT NULL DEFAULT false,
                attempts INTEGER NOT NULL DEFAULT 0,
                computed_at BIGINT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_outcomes_ts ON alert_outcomes(ts)")
        # Résolution des bougies utilisées (15 ou 60 min) : à 60 min, l'horizon
        # 1 h n'est pas mesurable et ne doit pas rester « en attente ».
        conn.execute("ALTER TABLE alert_outcomes ADD COLUMN IF NOT EXISTS resolution_min INTEGER NOT NULL DEFAULT 15")
        # Résultat net : glissement aller-retour relevé à l'alerte, et funding
        # cumulé d'un acheteur sur chaque horizon (moins celui du BTC pour les
        # cryptos, puisque la position est couverte en BTC).
        for col in ("slip", "fund_1h", "fund_4h", "fund_24h"):
            conn.execute(f"ALTER TABLE alert_outcomes ADD COLUMN IF NOT EXISTS {col} DOUBLE PRECISION")
        conn.execute("ALTER TABLE alert_outcomes ADD COLUMN IF NOT EXISTS fund_tries SMALLINT NOT NULL DEFAULT 0")

        # Témoin du track record : indice horaire équipondéré des marchés alertés
        # (remplace baseline_days, conservée mais plus alimentée).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS market_hours (
                segment TEXT NOT NULL,
                hour INTEGER NOT NULL,
                sum_ret DOUBLE PRECISION NOT NULL,
                n INTEGER NOT NULL,
                PRIMARY KEY (segment, hour)
            )
            """
        )

        # Bot Telegram. Pas de compte utilisateur : un navigateur crée un
        # abonnement identifié par un code aléatoire (seul son empreinte est
        # stockée), que Telegram nous renvoie quand l'utilisateur appuie sur
        # « Démarrer » — c'est ce qui relie le code à une conversation.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tg_subs (
                code_hash TEXT PRIMARY KEY,
                chat_id BIGINT,
                created_ts BIGINT NOT NULL,
                linked_ts BIGINT,
                min_notional DOUBLE PRECISION NOT NULL DEFAULT 25000,
                critical_alerts BOOLEAN NOT NULL DEFAULT FALSE
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tg_subs_chat ON tg_subs(chat_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tg_wallets (
                code_hash TEXT NOT NULL REFERENCES tg_subs(code_hash) ON DELETE CASCADE,
                address TEXT NOT NULL,
                label TEXT NOT NULL,
                PRIMARY KEY (code_hash, address)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tg_wallets_addr ON tg_wallets(address)")
        # Curseur de lecture par wallet, partagé entre abonnés : un wallet suivi
        # par dix personnes n'est interrogé qu'une fois par passage.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wallet_cursors (
                address TEXT PRIMARY KEY,
                cursor_ms BIGINT NOT NULL,
                checked_ts BIGINT NOT NULL DEFAULT 0
            )
            """
        )

        # Historique journalier des perps (simulateur de scénarios BTC) : une
        # ligne par coin, cours de clôture UTC du premier jour coté au dernier
        # jour complet. `tried_day` évite qu'un coin en échec ne bloque la passe.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS price_history (
                coin TEXT PRIMARY KEY,
                first_day INTEGER NOT NULL,
                updated_day INTEGER NOT NULL,
                tried_day INTEGER NOT NULL DEFAULT 0,
                delisted BOOLEAN NOT NULL DEFAULT FALSE,
                closes JSONB NOT NULL,
                volumes JSONB NOT NULL DEFAULT '[]'::jsonb
            )
            """
        )

        # Migration unique : avant la double résolution, les alertes de plus de
        # ~52 jours étaient tentées en bougies de 15 min (indisponibles si loin)
        # et épuisaient leurs tentatives sans mesure. On les réarme une fois ;
        # la marque en kv empêche de masquer, aux démarrages suivants, de vrais
        # échecs.
        done = conn.execute("SELECT 1 FROM kv WHERE key = 'migration_outcomes_dual_resolution'").fetchone()
        if not done:
            conn.execute(
                "UPDATE alert_outcomes SET attempts = 0 "
                "WHERE px0 IS NULL AND ret_1h IS NULL AND ret_4h IS NULL AND resolution_min = 15"
            )
            conn.execute(
                "INSERT INTO kv (key, ts, value) VALUES ('migration_outcomes_dual_resolution', %s, '{}'::jsonb) "
                "ON CONFLICT (key) DO NOTHING",
                (int(time.time() * 1000),),
            )

    _apply_idle_session_timeout()


def _apply_idle_session_timeout() -> None:
    """Fait expirer côté serveur les sessions laissées ouvertes.

    Une fonction serverless est gelée entre deux invocations sans fermer sa
    connexion : sous une pointe de trafic, les connexions abandonnées
    s'accumulent. L'instance est partagée avec d'autres bases de production et
    plafonne à max_connections=100 — les laisser filer pénaliserait les
    voisines. Postgres les récupère donc lui-même après inactivité.

    Best-effort : un rôle sans droit de modifier ses propres options ne doit pas
    faire échouer l'initialisation.
    """
    try:
        with get_conn() as conn:
            conn.execute(
                "ALTER ROLE CURRENT_USER SET idle_session_timeout = '120s'"
            )
    except Exception:
        pass


# --- État partagé (remplace les caches mémoire) ------------------------------
def kv_set(key: str, ts: int, value: Any) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO kv (key, ts, value) VALUES (%s, %s, %s) "
            "ON CONFLICT (key) DO UPDATE SET ts = EXCLUDED.ts, value = EXCLUDED.value",
            (key, ts, Jsonb(value)),
        )


def kv_get(key: str) -> tuple[int, Any] | None:
    """Retourne (ts, value) ou None si la clé n'existe pas."""
    with get_conn() as conn:
        row = conn.execute("SELECT ts, value FROM kv WHERE key = %s", (key,)).fetchone()
    if row is None:
        return None
    return row["ts"], row["value"]


def try_claim(key: str, now_ms: int, min_interval_ms: int) -> bool:
    """Réservation ATOMIQUE d'un créneau : vrai si personne ne l'a prise depuis
    `min_interval_ms`.

    Un seul aller-retour, sans fenêtre de course : l'UPSERT ne met à jour la
    ligne que si l'ancienne réservation est expirée, et RETURNING ne renvoie
    rien sinon. Deux appels simultanés ne peuvent donc pas réussir tous les deux
    — contrairement à un « lire puis écrire » en deux temps.
    """
    with get_conn() as conn:
        row = conn.execute(
            "INSERT INTO kv (key, ts, value) VALUES (%(k)s, %(now)s, '{}'::jsonb) "
            "ON CONFLICT (key) DO UPDATE SET ts = EXCLUDED.ts "
            "WHERE kv.ts <= %(threshold)s "
            "RETURNING ts",
            {"k": key, "now": now_ms, "threshold": now_ms - min_interval_ms},
        ).fetchone()
    return row is not None


# --- Snapshots ---------------------------------------------------------------
def insert_snapshots(rows: Iterable[tuple]) -> None:
    """rows: iterable de (coin, ts, mark_px, funding, open_interest, day_ntl_vlm)"""
    rows = list(rows)
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            # COPY plutôt qu'executemany : ~200 lignes par cycle, un seul aller-retour.
            with cur.copy(
                "COPY snapshots (coin, ts, mark_px, funding, open_interest, day_ntl_vlm) FROM STDIN"
            ) as copy:
                for r in rows:
                    copy.write_row(r)


def purge_old_snapshots() -> int:
    cutoff = int(time.time() * 1000) - config.SNAPSHOT_RETENTION_SEC * 1000
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM snapshots WHERE ts < %s", (cutoff,))
        return cur.rowcount


def downsample_snapshots() -> int:
    """Réduit la résolution des snapshots anciens.

    Pour chaque coin, les snapshots plus vieux que DOWNSAMPLE_FULL_RES_SEC sont
    regroupés en buckets de DOWNSAMPLE_BUCKET_SEC. Dans chaque bucket on garde
    un seul point représentatif (le plus proche du centre du bucket), les autres
    sont supprimés.

    Contrairement à la version SQLite (qui rapatriait toutes les lignes anciennes
    en Python pour choisir les représentants), le calcul se fait entièrement côté
    serveur : sur une base distante le transfert dominait le coût.

    Retourne le nombre de lignes supprimées. Sans effet sur les snapshots récents
    (pleine résolution conservée pour les alertes).
    """
    now_ms = int(time.time() * 1000)
    full_res_cutoff = now_ms - config.DOWNSAMPLE_FULL_RES_SEC * 1000
    bucket_ms = config.DOWNSAMPLE_BUCKET_SEC * 1000

    with get_conn() as conn:
        cur = conn.execute(
            """
            WITH ranked AS (
                SELECT
                    id,
                    ROW_NUMBER() OVER (
                        PARTITION BY coin, (ts / %(bucket)s)
                        ORDER BY ABS(ts - ((ts / %(bucket)s) * %(bucket)s + %(half)s)) ASC, id ASC
                    ) AS rn
                FROM snapshots
                WHERE ts < %(cutoff)s
            )
            DELETE FROM snapshots
            WHERE id IN (SELECT id FROM ranked WHERE rn > 1)
            """,
            {"bucket": bucket_ms, "half": bucket_ms // 2, "cutoff": full_res_cutoff},
        )
        return cur.rowcount


def get_db_stats() -> dict:
    """Stats pour monitoring (route /api/db/stats)."""
    now_ms = int(time.time() * 1000)
    full_res_cutoff = now_ms - config.DOWNSAMPLE_FULL_RES_SEC * 1000
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*)                         AS total,
                MIN(ts)                          AS min_ts,
                COUNT(*) FILTER (WHERE ts >= %s) AS full_res,
                COUNT(DISTINCT coin)             AS coins
            FROM snapshots
            """,
            (full_res_cutoff,),
        ).fetchone()
        alerts = conn.execute(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE active = 1) AS active FROM alerts"
        ).fetchone()
        size = conn.execute("SELECT pg_database_size(current_database()) AS bytes").fetchone()

    total = row["total"] or 0
    full_res = row["full_res"] or 0
    min_ts = row["min_ts"]
    span_h = ((now_ms - min_ts) / 3_600_000) if min_ts else 0
    return {
        "snapshots_total": total,
        "snapshots_full_res": full_res,
        "snapshots_downsampled": total - full_res,
        "oldest_snapshot_age_h": round(span_h, 1),
        "distinct_coins": row["coins"] or 0,
        "alerts_total": alerts["total"] or 0,
        "alerts_active": alerts["active"] or 0,
        "db_size_mb": round((size["bytes"] or 0) / 1024 / 1024, 1),
        "config": {
            "full_res_hours": config.DOWNSAMPLE_FULL_RES_SEC / 3600,
            "bucket_minutes": config.DOWNSAMPLE_BUCKET_SEC / 60,
            "retention_days": config.SNAPSHOT_RETENTION_SEC / 86400,
        },
    }


# --- Lectures d'historique groupées ------------------------------------------
# Le moteur d'alertes et le score de confluence ont besoin, pour CHAQUE coin :
#   - le snapshot le plus proche de (now - OI_LOOKBACK) et de (now - PRICE_LOOKBACK)
#   - le taux de volume sur la fenêtre courte et sur la baseline
# En SQLite locale, 4 requêtes x ~200 coins passaient inaperçues. Sur une base
# distante, ~800 allers-retours coûteraient plusieurs dizaines de secondes — au
# delà du budget d'une fonction serverless. On charge donc tout en 4 requêtes.


@dataclass
class HistoryContext:
    """Historique pré-chargé pour un cycle d'évaluation complet."""

    now_ms: int
    # coin -> snapshot le plus proche de la cible (mark_px, open_interest, ts...)
    oi_prev: dict[str, dict] = field(default_factory=dict)
    price_prev: dict[str, dict] = field(default_factory=dict)
    # coin -> taux de volume en USD/sec (None = historique insuffisant)
    vol_recent: dict[str, float | None] = field(default_factory=dict)
    vol_baseline: dict[str, float | None] = field(default_factory=dict)

    def snapshot_at_oi_lookback(self, coin: str) -> dict | None:
        return self.oi_prev.get(coin)

    def snapshot_at_price_lookback(self, coin: str) -> dict | None:
        return self.price_prev.get(coin)

    def volume_rate(self, coin: str) -> float | None:
        return self.vol_recent.get(coin)

    def avg_volume_rate(self, coin: str) -> float | None:
        return self.vol_baseline.get(coin)


def _nearest_snapshots(
    conn: psycopg.Connection, target_ms: int, tolerance_ms: int
) -> dict[str, dict]:
    """Pour chaque coin, le snapshot dont le ts est le plus proche de target_ms.

    Tolérance 10 min = 2x le bucket de downsampling (5 min), pour garantir de
    toujours trouver un représentant même en zone downsamplée.
    """
    rows = conn.execute(
        """
        SELECT DISTINCT ON (coin) coin, ts, mark_px, funding, open_interest, day_ntl_vlm
        FROM snapshots
        WHERE ts BETWEEN %(lo)s AND %(hi)s
        ORDER BY coin, ABS(ts - %(target)s) ASC
        """,
        {"lo": target_ms - tolerance_ms, "hi": target_ms + tolerance_ms, "target": target_ms},
    ).fetchall()
    return {r["coin"]: r for r in rows}


def _volume_rates(
    conn: psycopg.Connection, since_ms: int, now_ms: int
) -> dict[str, float | None]:
    """Taux d'arrivée du volume (USD/sec) par coin sur la fenêtre.

    On mesure l'évolution du volume cumulé 24h (dayNtlVlm) entre le début et la
    fin de la fenêtre. Ce volume *décroît* naturellement (vieilles transactions
    qui sortent de la fenêtre 24h) ; un *pic d'activité* le fait croître plus
    vite qu'il ne décroît. Le signal utilisable est donc la pente observée.

    None si la fenêtre ne contient qu'un seul point (pas assez d'historique) ;
    une valeur négative signale simplement l'absence de pic.
    """
    rows = conn.execute(
        """
        SELECT
            coin,
            MIN(ts) AS first_ts,
            MAX(ts) AS last_ts,
            (array_agg(day_ntl_vlm ORDER BY ts ASC))[1]  AS first_vlm,
            (array_agg(day_ntl_vlm ORDER BY ts DESC))[1] AS last_vlm
        FROM snapshots
        WHERE ts BETWEEN %s AND %s
        GROUP BY coin
        """,
        (since_ms, now_ms),
    ).fetchall()

    rates: dict[str, float | None] = {}
    for r in rows:
        delta_sec = (r["last_ts"] - r["first_ts"]) / 1000.0
        if delta_sec <= 0:
            rates[r["coin"]] = None
            continue
        rates[r["coin"]] = (r["last_vlm"] - r["first_vlm"]) / delta_sec
    return rates


def load_history_context(now_ms: int | None = None) -> HistoryContext:
    """Charge en 3-4 requêtes tout l'historique nécessaire à un cycle d'évaluation."""
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    tolerance_ms = 10 * 60 * 1000

    oi_target = now_ms - config.OI_LOOKBACK_MIN * 60 * 1000
    price_target = now_ms - config.PRICE_LOOKBACK_MIN * 60 * 1000

    with get_conn() as conn:
        oi_prev = _nearest_snapshots(conn, oi_target, tolerance_ms)
        # Les deux lookbacks sont identiques par défaut (60 min) : on évite
        # alors la seconde requête.
        price_prev = (
            oi_prev
            if price_target == oi_target
            else _nearest_snapshots(conn, price_target, tolerance_ms)
        )
        vol_recent = _volume_rates(conn, now_ms - config.VOLUME_RECENT_MIN * 60 * 1000, now_ms)
        vol_baseline = _volume_rates(
            conn, now_ms - config.VOLUME_BASELINE_MIN * 60 * 1000, now_ms
        )

    return HistoryContext(
        now_ms=now_ms,
        oi_prev=oi_prev,
        price_prev=price_prev,
        vol_recent=vol_recent,
        vol_baseline=vol_baseline,
    )


# --- Alerts ------------------------------------------------------------------
def get_active_alerts_map() -> dict[tuple[str, str], dict]:
    """Toutes les alertes actives, indexées par (coin, criterion).

    Une seule requête en début de cycle remplace un SELECT par couple évalué.
    """
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM alerts WHERE active = 1").fetchall()
    return {(r["coin"], r["criterion"]): r for r in rows}


def get_recently_resolved_map(since_ms: int) -> dict[tuple[str, str], dict]:
    """Dernière alerte terminée (résolue ou acquittée) depuis `since_ms`, par couple."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (coin, criterion) coin, criterion, severity, resolved_ts "
            "FROM alerts WHERE active = 0 AND resolved_ts > %s "
            "ORDER BY coin, criterion, resolved_ts DESC",
            (since_ms,),
        ).fetchall()
    return {(r["coin"], r["criterion"]): r for r in rows}


def insert_alerts_bulk(rows: list[tuple]) -> int:
    """Insère plusieurs alertes actives en un aller-retour.

    rows: (coin, ts, criterion, severity, message, details_dict, score, direction)
    Un couple (coin, criterion) déjà actif est ignoré silencieusement — garanti
    par l'index unique partiel, donc sûr même si deux crons se chevauchent.
    """
    if not rows:
        return 0
    payload = [
        (coin, ts, crit, sev, msg, Jsonb(details), score, direction)
        for (coin, ts, crit, sev, msg, details, score, direction) in rows
    ]
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO alerts "
                "(coin, ts, criterion, severity, message, details, active, score, direction) "
                "VALUES (%s, %s, %s, %s, %s, %s, 1, %s, %s) ON CONFLICT DO NOTHING",
                payload,
            )
            return cur.rowcount


def update_confluence_alerts_bulk(rows: list[tuple]) -> int:
    """Rafraîchit en lot les alertes de confluence actives.

    Contrairement aux alertes classiques (un seuil fixe), le score de confluence
    évolue à chaque cycle — on rafraîchit donc l'alerte existante tant qu'elle
    reste active pour refléter l'amplitude courante.

    rows: (coin, criterion, score, direction, message, severity, details_dict)
    """
    if not rows:
        return 0
    payload = [
        (score, direction, message, severity, Jsonb(details), coin, criterion)
        for (coin, criterion, score, direction, message, severity, details) in rows
    ]
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE alerts SET score = %s, direction = %s, message = %s, "
                "severity = %s, details = %s "
                "WHERE coin = %s AND criterion = %s AND active = 1",
                payload,
            )
            return cur.rowcount


def resolve_alerts_bulk(pairs: list[tuple[str, str]], ts: int) -> int:
    """Résout en une requête toutes les alertes actives des couples donnés."""
    if not pairs:
        return 0
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE alerts SET active = 0, resolved_ts = %s "
            "WHERE active = 1 AND (coin, criterion) IN "
            "(SELECT unnest(%s::text[]), unnest(%s::text[]))",
            (ts, [p[0] for p in pairs], [p[1] for p in pairs]),
        )
        return cur.rowcount


def get_alerts(limit: int = 100, only_active: bool = True, exclude: list[str] | None = None) -> list[dict]:
    with get_conn() as conn:
        q = "SELECT * FROM alerts WHERE criterion <> ALL(%s)"
        if only_active:
            q += " AND active = 1 AND acknowledged = 0"
        q += " ORDER BY ts DESC LIMIT %s"
        return conn.execute(q, (exclude or [], limit)).fetchall()


def get_alert(alert_id: int) -> dict | None:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM alerts WHERE id = %s", (alert_id,)).fetchone()


def acknowledge_alert(alert_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            # resolved_ts marque la fin : le refroidissement s'applique aussi à
            # un acquittement (sinon l'alerte renaîtrait au cycle suivant si la
            # condition persiste, notification comprise).
            "UPDATE alerts SET acknowledged = 1, active = 0, resolved_ts = COALESCE(resolved_ts, %s) WHERE id = %s",
            (int(time.time() * 1000), alert_id),
        )
        return cur.rowcount > 0


def acknowledge_all(exclude: list[str] | None = None) -> int:
    """Acquitte les alertes actives, sauf les critères exclus (ceux que
    l'utilisateur a masqués et n'a donc pas vus). Retourne le nb affecté."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE alerts SET acknowledged = 1, active = 0, resolved_ts = COALESCE(resolved_ts, %s) "
            "WHERE active = 1 AND criterion <> ALL(%s)",
            (int(time.time() * 1000), exclude or []),
        )
        return cur.rowcount


def count_active_alerts() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM alerts WHERE active = 1").fetchone()["n"]


# --- Track record des alertes -------------------------------------------------
# Une alerte qui ne peut jamais être mesurée (coin délisté, bougies absentes)
# resterait sinon « en attente » et serait retraitée indéfiniment.
MAX_OUTCOME_ATTEMPTS = 6


def pending_alert_outcomes(now_ms: int, horizon_ms: list[int], lookback_days: int) -> list[dict]:
    """Alertes dont au moins un horizon est arrivé à maturité sans résultat.

    `horizon_ms` : délais (croissants) après lesquels chaque horizon est mesurable.
    Une alerte n'est donc reprise qu'à la maturation d'un nouvel horizon.
    """
    from .track_record import signal_sign  # import local : évite un cycle d'import

    h1, h4, h24 = horizon_ms
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.coin, a.ts, a.criterion, a.severity, a.details, a.direction
            FROM alerts a
            LEFT JOIN alert_outcomes o ON o.alert_id = a.id
            WHERE a.ts > %(since)s
              -- Un arbitrage delta-neutre ne se juge pas à la hausse du coin :
              -- il est exclu du track record de prix.
              AND a.criterion <> 'funding_arb'
              -- OI tombé à zéro : fermeture de marché, pas un signal.
              AND NOT (a.criterion = 'open_interest' AND COALESCE((a.details->>'oi_now')::float, 1) <= 0)
              AND COALESCE(o.attempts, 0) < %(max_attempts)s
              AND (
                    (o.ret_1h IS NULL AND COALESCE(o.resolution_min, 15) = 15 AND a.ts < %(t1)s)
                 OR (o.ret_4h IS NULL AND a.ts < %(t4)s)
                 OR (o.ret_24h IS NULL AND a.ts < %(t24)s)
              )
            ORDER BY a.ts
            LIMIT 3000
            """,
            {
                "since": now_ms - lookback_days * 86400_000,
                "max_attempts": MAX_OUTCOME_ATTEMPTS,
                "t1": now_ms - h1,
                "t4": now_ms - h4,
                "t24": now_ms - h24,
            },
        ).fetchall()
    return [
        {
            "alert_id": r["id"],
            "coin": r["coin"],
            "ts": r["ts"],
            "criterion": r["criterion"],
            "severity": r["severity"],
            "sign": signal_sign(r["criterion"], r["details"], r["direction"]),
            "slip": (r["details"] or {}).get("impact"),
        }
        for r in rows
    ]


def upsert_alert_outcomes(rows: list[dict], now_ms: int) -> None:
    """Enregistre les résultats sans jamais effacer un horizon déjà mesuré."""
    if not rows:
        return
    payload = [
        (
            r["alert_id"], r["coin"], r["ts"], r["criterion"], r["severity"], r["sign"], r.get("px0"),
            r.get("ret_1h"), r.get("ret_4h"), r.get("ret_24h"),
            r.get("btc_1h"), r.get("btc_4h"), r.get("btc_24h"),
            bool(r.get("complete")), r.get("resolution_min", 15), now_ms, r.get("slip"),
        )
        for r in rows
    ]
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO alert_outcomes
                    (alert_id, coin, ts, criterion, severity, sign, px0,
                     ret_1h, ret_4h, ret_24h, btc_1h, btc_4h, btc_24h, complete, resolution_min, attempts, computed_at, slip)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, %s)
                ON CONFLICT (alert_id) DO UPDATE SET
                    px0 = COALESCE(alert_outcomes.px0, EXCLUDED.px0),
                    ret_1h = COALESCE(alert_outcomes.ret_1h, EXCLUDED.ret_1h),
                    ret_4h = COALESCE(alert_outcomes.ret_4h, EXCLUDED.ret_4h),
                    ret_24h = COALESCE(alert_outcomes.ret_24h, EXCLUDED.ret_24h),
                    btc_1h = COALESCE(alert_outcomes.btc_1h, EXCLUDED.btc_1h),
                    btc_4h = COALESCE(alert_outcomes.btc_4h, EXCLUDED.btc_4h),
                    btc_24h = COALESCE(alert_outcomes.btc_24h, EXCLUDED.btc_24h),
                    complete = alert_outcomes.complete OR EXCLUDED.complete,
                    resolution_min = EXCLUDED.resolution_min,
                    slip = COALESCE(alert_outcomes.slip, EXCLUDED.slip),
                    attempts = alert_outcomes.attempts + 1,
                    computed_at = EXCLUDED.computed_at
                """,
                payload,
            )


def alert_outcomes_rows(lookback_days: int) -> list[dict]:
    since = int(time.time() * 1000) - lookback_days * 86400_000
    with get_conn() as conn:
        return conn.execute(
            "SELECT coin, ts, criterion, severity, sign, ret_1h, ret_4h, ret_24h, btc_1h, btc_4h, btc_24h, "
            "slip, fund_1h, fund_4h, fund_24h "
            "FROM alert_outcomes WHERE ts > %s AND (ret_1h IS NOT NULL OR ret_4h IS NOT NULL)",
            (since,),
        ).fetchall()


_NEEDS_FUNDING = "fund_24h IS NULL AND fund_tries < 3 AND ts > %(since)s AND ts < %(ripe)s AND ret_4h IS NOT NULL"


def outcomes_missing_funding(since_ms: int, ripe_ms: int, coins: int) -> list[dict]:
    """Alertes sans funding, pour les `coins` marchés en attente depuis le plus longtemps."""
    with get_conn() as conn:
        return conn.execute(
            f"WITH c AS (SELECT coin, min(ts) AS oldest FROM alert_outcomes WHERE {_NEEDS_FUNDING} "
            "GROUP BY coin ORDER BY oldest, coin LIMIT %(coins)s) "
            f"SELECT o.alert_id, o.coin, o.ts FROM (SELECT * FROM alert_outcomes WHERE {_NEEDS_FUNDING}) o "
            "JOIN c USING (coin) ORDER BY c.oldest, o.coin, o.ts",
            {"since": since_ms, "ripe": ripe_ms, "coins": coins},
        ).fetchall()


def set_outcome_funding(rows: list[tuple[float | None, float | None, float | None, int]]) -> None:
    """(1 h, 4 h, 24 h, alert_id). Un essai infructueux est compté : un marché sans
    historique de funding ne doit pas bloquer la file."""
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE alert_outcomes SET fund_1h = %s, fund_4h = %s, fund_24h = %s, fund_tries = fund_tries + 1 "
                "WHERE alert_id = %s",
                rows,
            )


OUTCOME_EXPORT_COLUMNS = (
    "alert_id", "coin", "ts", "criterion", "severity", "sign", "magnitude", "resolution_min",
    "ret_1h", "ret_4h", "ret_24h", "btc_1h", "btc_4h", "btc_24h",
)


def alert_outcomes_export(after_id: int, limit: int) -> list[list]:
    """Résultats bruts, alerte par alerte, dans l'ordre des identifiants
    (lecture seule, paginé). `magnitude` : variation ou funding ayant déclenché."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT o.alert_id, o.coin, o.ts, o.criterion, o.severity, o.sign, "
            "COALESCE(a.details->>'delta_pct', a.details->>'funding')::float AS magnitude, o.resolution_min, "
            "o.ret_1h, o.ret_4h, o.ret_24h, o.btc_1h, o.btc_4h, o.btc_24h "
            "FROM alert_outcomes o LEFT JOIN alerts a ON a.id = o.alert_id "
            "WHERE o.alert_id > %s ORDER BY o.alert_id LIMIT %s",
            (after_id, limit),
        ).fetchall()
    return [[round(v, 6) if isinstance(v, float) else v for v in (r[c] for c in OUTCOME_EXPORT_COLUMNS)] for r in rows]


# Indice horaire du marché (témoin du track record) : somme et nombre des
# rendements horaires, par segment. Additif, donc alimenté marché par marché.
def alerted_coins(since_ms: int) -> list[dict]:
    with get_conn() as conn:
        return conn.execute(
            "SELECT coin, MIN(ts) AS first_ts FROM alert_outcomes WHERE ts > %s GROUP BY coin", (since_ms,)
        ).fetchall()


def add_market_hours(rows: list[tuple[str, int, float, int]], state_key: str, now_ms: int, state: dict) -> None:
    """Ajoute des rendements à l'indice et avance les curseurs dans la MÊME
    transaction : un échec entre les deux compterait des heures deux fois."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO market_hours (segment, hour, sum_ret, n) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (segment, hour) DO UPDATE SET "
                "sum_ret = market_hours.sum_ret + EXCLUDED.sum_ret, n = market_hours.n + EXCLUDED.n",
                rows,
            )
        conn.execute(
            "INSERT INTO kv (key, ts, value) VALUES (%s, %s, %s) "
            "ON CONFLICT (key) DO UPDATE SET ts = EXCLUDED.ts, value = EXCLUDED.value",
            (state_key, now_ms, Jsonb(state)),
        )


def reset_market_hours(segment: str, state_key: str, now_ms: int, state: dict) -> None:
    """Vide l'indice d'un segment pour le reconstruire depuis les bougies.
    Même transaction que l'état : sinon des heures compteraient deux fois."""
    with get_conn() as conn:
        conn.execute("DELETE FROM market_hours WHERE segment = %s", (segment,))
        conn.execute(
            "INSERT INTO kv (key, ts, value) VALUES (%s, %s, %s) "
            "ON CONFLICT (key) DO UPDATE SET ts = EXCLUDED.ts, value = EXCLUDED.value",
            (state_key, now_ms, Jsonb(state)),
        )


def market_hours_rows(since_hour: int) -> list[dict]:
    with get_conn() as conn:
        return conn.execute(
            "SELECT segment, hour, sum_ret, n FROM market_hours WHERE hour >= %s", (since_hour,)
        ).fetchall()


# --- Leaderboard : photos quotidiennes ----------------------------------------
def insert_leaderboard_snapshot(day: str, rows: list[dict]) -> int:
    """Insère la photo du jour (idempotent : une seule photo par jour et adresse).

    rows : lignes distillées (clés compactes, cf. leaderboard.distill).
    """
    if not rows:
        return 0
    payload = [
        (day, r["a"], r["av"], r["pw"], r["pm"], r["pa"], r["rm"], r["vm"], r["pr"])
        for r in rows
    ]
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO leaderboard_snapshots "
                "(day, address, account_value, pnl_week, pnl_month, pnl_all, roi_month, vlm_month, profile) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                payload,
            )
            return cur.rowcount


def leaderboard_snapshot_days() -> list[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT day FROM leaderboard_snapshots ORDER BY day"
        ).fetchall()
    return [r["day"].isoformat() for r in rows]


# --- Métriques globales : historique -----------------------------------------
def insert_global_metrics_history(rows: list[tuple[int, str, float]]) -> None:
    """rows: liste de (ts, metric, value)."""
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO global_metrics_history (ts, metric, value) VALUES (%s, %s, %s)",
                rows,
            )


def get_global_metrics_history(metric: str, since_ms: int, bucket_ms: int) -> list[dict]:
    """Historique d'une métrique depuis since_ms, trié, moyenné par tranche de
    `bucket_ms` : 30 jours bruts font ~8 000 points, 330 Ko pour un graphique."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT max(ts) AS ts, avg(value) AS value FROM global_metrics_history "
            "WHERE metric = %s AND ts >= %s GROUP BY ts / %s ORDER BY 1",
            (metric, since_ms, bucket_ms),
        ).fetchall()
    return [{"ts": r["ts"], "value": r["value"]} for r in rows]


def get_latest_global_metrics(metric: str) -> dict | None:
    """Dernier point d'une métrique (pour calcul du delta)."""
    with get_conn() as conn:
        r = conn.execute(
            "SELECT ts, value FROM global_metrics_history "
            "WHERE metric = %s ORDER BY ts DESC LIMIT 1",
            (metric,),
        ).fetchone()
    if r is None:
        return None
    return {"ts": r["ts"], "value": r["value"]}


def get_global_metric_at(metric: str, ts_ms: int, tolerance_ms: int) -> float | None:
    """Valeur enregistrée la plus proche de `ts_ms` ; None s'il n'y en a pas à
    moins de `tolerance_ms` (trou de collecte)."""
    with get_conn() as conn:
        r = conn.execute(
            "SELECT value FROM global_metrics_history "
            "WHERE metric = %s AND ts BETWEEN %s AND %s ORDER BY abs(ts - %s) LIMIT 1",
            (metric, ts_ms - tolerance_ms, ts_ms + tolerance_ms, ts_ms),
        ).fetchone()
    return r["value"] if r else None


# Variation sur 24 h de chaque crypto, date par date (cf. breadth.py).
def breadth_put(rows: list[tuple[int, dict[str, int]]]) -> None:
    """Ajoute des relevés. Une valeur déjà enregistrée l'emporte : un relevé en
    direct est plus exact qu'une reconstitution."""
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as c:
            c.executemany(
                "INSERT INTO breadth_history (ts, changes) VALUES (%s, %s) "
                "ON CONFLICT (ts) DO UPDATE SET changes = EXCLUDED.changes || breadth_history.changes",
                [(ts, Jsonb(changes)) for ts, changes in rows],
            )


def breadth_trim(fine_before_ms: int, before_ms: int) -> int:
    """Ne garde qu'un relevé par heure avant `fine_before_ms`, rien avant `before_ms`."""
    with get_conn() as conn:
        return conn.execute(
            "DELETE FROM breadth_history WHERE ts < %s OR (ts < %s AND ts %% 3600000 <> 0)", (before_ms, fine_before_ms)
        ).rowcount


def breadth_rows(since_ms: int, step_ms: int) -> list[dict]:
    with get_conn() as conn:
        return conn.execute(
            "SELECT ts, changes FROM breadth_history WHERE ts >= %s AND ts %% %s = 0 ORDER BY ts", (since_ms, step_ms)
        ).fetchall()


# Open interest, volume et funding de chaque crypto, date par date (cf. by_coin.py).
_BY_COIN_MERGE = "ON CONFLICT (ts) DO UPDATE SET " + ", ".join(
    f"{f} = EXCLUDED.{f} || by_coin_history.{f}" for f in ("oi", "vol", "funding")
)


def by_coin_put(rows: list[tuple[int, dict[str, dict[str, int]]]]) -> None:
    """Ajoute des relevés ; une valeur déjà enregistrée l'emporte."""
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as c:
            c.executemany(
                f"INSERT INTO by_coin_history (ts, oi, vol, funding) VALUES (%s, %s, %s, %s) {_BY_COIN_MERGE}",
                [(ts, *(Jsonb(r.get(f, {})) for f in ("oi", "vol", "funding"))) for ts, r in rows],
            )


def by_coin_trim(fine_before_ms: int, before_ms: int) -> int:
    with get_conn() as conn:
        return conn.execute(
            "DELETE FROM by_coin_history WHERE ts < %s OR (ts < %s AND ts %% 3600000 <> 0)", (before_ms, fine_before_ms)
        ).rowcount


def by_coin_rows(field: str, since_ms: int, step_ms: int) -> list[dict]:
    if field not in ("oi", "vol", "funding"):
        raise ValueError(field)
    with get_conn() as conn:
        return conn.execute(
            f'SELECT ts, {field} AS "values" FROM by_coin_history WHERE ts >= %s AND ts %% %s = 0 ORDER BY ts',
            (since_ms, step_ms),
        ).fetchall()


def by_coin_from_snapshots(fine_since_ms: int) -> int:
    """Reprend les clichés des cryptos : un par heure, un par 10 min depuis
    `fine_since_ms`. Tout se calcule côté serveur."""
    with get_conn() as conn:
        return conn.execute(
            f"""
            INSERT INTO by_coin_history (ts, oi, vol, funding)
            SELECT slot, jsonb_object_agg(coin, round((open_interest * mark_px / 1e3)::numeric)),
                   jsonb_object_agg(coin, round((day_ntl_vlm / 1e3)::numeric)),
                   jsonb_object_agg(coin, round((funding * 1e8)::numeric))
            FROM (
                SELECT DISTINCT ON (coin, ts / 600000) coin, ts / 600000 * 600000 AS slot,
                       open_interest, mark_px, day_ntl_vlm, funding
                FROM snapshots
                WHERE position(':' in coin) = 0 AND ts %% 600000 < 300000
                  AND (ts %% 3600000 < 300000 OR ts >= %s)
                ORDER BY coin, ts / 600000, ts
            ) s GROUP BY slot
            {_BY_COIN_MERGE}
            """,
            (fine_since_ms,),
        ).rowcount


def downsample_global_metrics() -> int:
    """Downsample l'historique des métriques globales (même logique que snapshots).

    Renvoie le nombre de lignes supprimées.
    """
    import time as _time

    now_ms = int(_time.time() * 1000)
    full_res_cutoff = now_ms - config.DOWNSAMPLE_FULL_RES_SEC * 1000
    bucket_ms = config.DOWNSAMPLE_BUCKET_SEC * 1000

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, ts, metric, value FROM global_metrics_history WHERE ts < %s",
            (full_res_cutoff,),
        ).fetchall()
        if not rows:
            return 0

        # Garde 1 point par (metric, bucket)
        buckets: dict[tuple[str, int], list[tuple[int, int]]] = {}
        for r in rows:
            bucket_start = (r["ts"] // bucket_ms) * bucket_ms
            center = bucket_start + bucket_ms // 2
            key = (r["metric"], bucket_start)
            buckets.setdefault(key, []).append((abs(r["ts"] - center), r["id"]))

        keep_ids = {min(cands, key=lambda x: x[0])[1] for cands in buckets.values()}
        to_delete = [r["id"] for r in rows if r["id"] not in keep_ids]
        if not to_delete:
            return 0

        # Batch delete
        deleted = 0
        BATCH = 500
        for i in range(0, len(to_delete), BATCH):
            chunk = to_delete[i : i + BATCH]
            placeholders = ",".join(["%s"] * len(chunk))
            cur = conn.execute(f"DELETE FROM global_metrics_history WHERE id IN ({placeholders})", chunk)
            deleted += cur.rowcount
        return deleted


# --- Bot Telegram -------------------------------------------------------------------
def tg_create_sub(code_hash: str, now_ms: int, min_notional: float) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO tg_subs (code_hash, created_ts, min_notional) VALUES (%s, %s, %s)",
            (code_hash, now_ms, min_notional),
        )


def tg_count_pending(since_ms: int) -> int:
    with get_conn() as conn:
        return conn.execute(
            "SELECT count(*) AS n FROM tg_subs WHERE chat_id IS NULL AND created_ts > %s", (since_ms,)
        ).fetchone()["n"]


def tg_get_sub(code_hash: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT s.code_hash, s.chat_id, s.linked_ts, s.min_notional, s.critical_alerts, "
            "(SELECT count(*) FROM tg_wallets w WHERE w.code_hash = s.code_hash) AS wallets "
            "FROM tg_subs s WHERE s.code_hash = %s",
            (code_hash,),
        ).fetchone()
    return dict(row) if row else None


def tg_link(code_hash: str, chat_id: int, now_ms: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE tg_subs SET chat_id = %s, linked_ts = %s WHERE code_hash = %s",
            (chat_id, now_ms, code_hash),
        )
        return cur.rowcount > 0


def tg_unlink_chat(chat_id: int) -> int:
    """/stop : la conversation ne reçoit plus rien, quel que soit le navigateur."""
    with get_conn() as conn:
        return conn.execute("DELETE FROM tg_subs WHERE chat_id = %s", (chat_id,)).rowcount


def tg_delete_sub(code_hash: str) -> int | None:
    with get_conn() as conn:
        row = conn.execute("DELETE FROM tg_subs WHERE code_hash = %s RETURNING chat_id", (code_hash,)).fetchone()
    return row["chat_id"] if row else None


def tg_update_sub(
    code_hash: str, min_notional: float, critical_alerts: bool, wallets: list[tuple[str, str]], now_ms: int
) -> bool:
    """Remplace la liste suivie d'un abonnement. Un wallet nouveau pour le
    serveur démarre son curseur maintenant : pas d'historique envoyé d'un coup."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE tg_subs SET min_notional = %s, critical_alerts = %s WHERE code_hash = %s",
            (min_notional, critical_alerts, code_hash),
        )
        if cur.rowcount == 0:
            return False
        conn.execute("DELETE FROM tg_wallets WHERE code_hash = %s", (code_hash,))
        with conn.cursor() as c:
            if wallets:
                c.executemany(
                    "INSERT INTO tg_wallets (code_hash, address, label) VALUES (%s, %s, %s)",
                    [(code_hash, a, label) for a, label in wallets],
                )
                c.executemany(
                    "INSERT INTO wallet_cursors (address, cursor_ms) VALUES (%s, %s) ON CONFLICT (address) DO NOTHING",
                    [(a, now_ms) for a, _ in wallets],
                )
        return True


def tg_chat_wallet_count(chat_id: int) -> int:
    with get_conn() as conn:
        return conn.execute(
            "SELECT count(DISTINCT w.address) AS n FROM tg_wallets w JOIN tg_subs s USING (code_hash) WHERE s.chat_id = %s",
            (chat_id,),
        ).fetchone()["n"]


def tg_watch_batch(limit: int) -> list[dict]:
    """Wallets suivis par au moins un abonnement relié, les moins récemment
    lus d'abord : au-delà de `limit`, la lecture tourne entre les cycles."""
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT c.address, c.cursor_ms
            FROM wallet_cursors c
            WHERE EXISTS (
                SELECT 1 FROM tg_wallets w JOIN tg_subs s USING (code_hash)
                WHERE w.address = c.address AND s.chat_id IS NOT NULL
            )
            ORDER BY c.checked_ts
            LIMIT %s
            """,
            (limit,),
        ).fetchall()


def tg_watchers(addresses: list[str]) -> list[dict]:
    if not addresses:
        return []
    with get_conn() as conn:
        return conn.execute(
            "SELECT w.address, w.label, s.chat_id, s.min_notional FROM tg_wallets w "
            "JOIN tg_subs s USING (code_hash) WHERE s.chat_id IS NOT NULL AND w.address = ANY(%s)",
            (addresses,),
        ).fetchall()


def tg_update_cursors(rows: list[tuple[str, int, int]]) -> None:
    """rows : (adresse, curseur, heure de lecture)."""
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as c:
            c.executemany(
                "UPDATE wallet_cursors SET cursor_ms = %s, checked_ts = %s WHERE address = %s",
                [(cursor, checked, a) for a, cursor, checked in rows],
            )


def tg_alert_chats() -> list[int]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT chat_id FROM tg_subs WHERE chat_id IS NOT NULL AND critical_alerts"
        ).fetchall()
    return [r["chat_id"] for r in rows]


def tg_gc(now_ms: int) -> dict:
    """Abonnements jamais reliés après 24 h, curseurs devenus orphelins."""
    with get_conn() as conn:
        subs = conn.execute(
            "DELETE FROM tg_subs WHERE chat_id IS NULL AND created_ts < %s", (now_ms - 86400_000,)
        ).rowcount
        cursors = conn.execute(
            "DELETE FROM wallet_cursors c WHERE NOT EXISTS (SELECT 1 FROM tg_wallets w WHERE w.address = c.address)"
        ).rowcount
    return {"subs": subs, "cursors": cursors}


# --- Historique journalier (scénarios BTC) ---------------------------------------
def price_history_status() -> dict[str, dict]:
    """{coin: {updated_day, tried_day, delisted}} — sans les cours, pour planifier."""
    with get_conn() as conn:
        rows = conn.execute("SELECT coin, updated_day, tried_day, delisted FROM price_history").fetchall()
    return {r["coin"]: r for r in rows}


def price_history_get(coins: list[str]) -> dict[str, dict]:
    if not coins:
        return {}
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT coin, first_day, updated_day, closes, volumes FROM price_history WHERE coin = ANY(%s)", (coins,)
        ).fetchall()
    return {r["coin"]: r for r in rows}


def price_history_upsert(rows: list[dict]) -> None:
    """rows : {coin, first_day, updated_day, tried_day, delisted, closes, volumes}."""
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as c:
            c.executemany(
                "INSERT INTO price_history (coin, first_day, updated_day, tried_day, delisted, closes, volumes) "
                "VALUES (%(coin)s, %(first_day)s, %(updated_day)s, %(tried_day)s, %(delisted)s, %(closes)s, %(volumes)s) "
                "ON CONFLICT (coin) DO UPDATE SET first_day = EXCLUDED.first_day, updated_day = EXCLUDED.updated_day, "
                "tried_day = EXCLUDED.tried_day, delisted = EXCLUDED.delisted, closes = EXCLUDED.closes, volumes = EXCLUDED.volumes",
                [{**r, "closes": Jsonb(r["closes"]), "volumes": Jsonb(r["volumes"])} for r in rows],
            )


def price_history_mark_tried(coins: list[str], day: int) -> None:
    if not coins:
        return
    with get_conn() as conn:
        conn.execute("UPDATE price_history SET tried_day = %s WHERE coin = ANY(%s)", (day, coins))


def price_history_all() -> list[dict]:
    with get_conn() as conn:
        return conn.execute("SELECT coin, first_day, updated_day, delisted, closes, volumes FROM price_history").fetchall()
