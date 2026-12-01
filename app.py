from contextlib import contextmanager
from datetime import datetime, timezone
import math
import os
import sqlite3
import time
import uuid

from flask import Flask, abort, jsonify, request

app = Flask(__name__)

ACTIONS = {
    "ON", "OFF", "BLINK",
    "HALF_CW", "HALF_CCW",
    "CW", "CCW", "STOP"
}


@contextmanager
def database():
    db = sqlite3.connect(
        os.getenv("BENCH_DB", "/tmp/benchlink.sqlite"),
        timeout=5
    )
    db.row_factory = sqlite3.Row

    try:
        with db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS samples (
                    value REAL,
                    stamp TEXT
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS commands (
                    id TEXT PRIMARY KEY,
                    action TEXT,
                    created REAL,
                    status TEXT
                )
            """)
            yield db
    finally:
        db.close()


def payload():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@app.after_request
def disable_api_cache(response):
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def dashboard():
    return DASHBOARD_HTML


@app.route("/api/temperature", methods=["GET", "POST"])
def temperature():
    with database() as db:
        if request.method == "POST":
            try:
                value = float(payload()["temperature_c"])
                if not math.isfinite(value):
                    raise ValueError
            except (KeyError, TypeError, ValueError, OverflowError):
                return jsonify(error="Expected a finite temperature_c"), 400

            stamp = datetime.now(timezone.utc).isoformat()
            db.execute(
                "INSERT INTO samples (value, stamp) VALUES (?, ?)",
                (value, stamp)
            )
            db.execute("""
                DELETE FROM samples
                WHERE rowid NOT IN (
                    SELECT rowid FROM samples
                    ORDER BY rowid DESC
                    LIMIT 120
                )
            """)
            return jsonify(ok=True), 201

        row = db.execute("""
            SELECT value, stamp
            FROM samples
            ORDER BY rowid DESC
            LIMIT 1
        """).fetchone()

        return jsonify(
            temperature_c=row["value"] if row else None,
            received_at=row["stamp"] if row else None
        )


def expire_old_commands(db):
    db.execute("""
        UPDATE commands
        SET status = 'expired'
        WHERE status = 'queued' AND created < ?
    """, (time.time() - 30,))


@app.get("/api/bench")
def bench():
    with database() as db:
        expire_old_commands(db)

        samples = [
            dict(row)
            for row in db.execute(
                "SELECT value, stamp FROM samples ORDER BY rowid"
            )
        ]

        last = db.execute("""
            SELECT action, status
            FROM commands
            ORDER BY rowid DESC
            LIMIT 1
        """).fetchone()

        return jsonify(
            samples=samples,
            last=dict(last) if last else None
        )


@app.post("/api/commands")
def submit_command():
    action = payload().get("action")

    if not isinstance(action, str) or action not in ACTIONS:
        abort(400)

    with database() as db:
        expire_old_commands(db)

        if action == "STOP":
            db.execute("""
                UPDATE commands
                SET status = 'cancelled'
                WHERE status = 'queued'
                  AND action IN (
                      'HALF_CW', 'HALF_CCW', 'CW', 'CCW', 'STOP'
                  )
            """)

        db.execute("""
            INSERT INTO commands (id, action, created, status)
            VALUES (?, ?, ?, 'queued')
        """, (uuid.uuid4().hex, action, time.time()))

        db.execute("""
            DELETE FROM commands
            WHERE status != 'queued'
              AND rowid NOT IN (
                  SELECT rowid FROM commands
                  ORDER BY rowid DESC
                  LIMIT 100
              )
        """)

    return jsonify(ok=True), 201


@app.get("/api/device/next")
def next_command():
    with database() as db:
        expire_old_commands(db)

        row = db.execute("""
            SELECT id, action
            FROM commands
            WHERE status = 'queued'
            ORDER BY (action = 'STOP') DESC, rowid
            LIMIT 1
        """).fetchone()

        return jsonify(command=dict(row) if row else None)


@app.post("/api/device/ack")
def acknowledge_command():
    command_id = payload().get("id")

    if not isinstance(command_id, str):
        abort(400)

    with database() as db:
        db.execute("""
            UPDATE commands
            SET status = 'acknowledged'
            WHERE id = ? AND status = 'queued'
        """, (command_id,))

    return jsonify(ok=True)


DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>BenchLink | Skillicon Technologies</title>

  <style>
    :root {
      color-scheme: light;
      --bg: #f4f5ef;
      --card: #ffffff;
      --fg: #17312b;
      --muted: #d0dbd1;
      --hero: #103d35;
      --accent: #ffd166;
      --danger-bg: #fff0eb;
      --danger: #ae3529;
    }

    :root[data-theme="dark"] {
      color-scheme: dark;
      --bg: #101b19;
      --card: #192925;
      --fg: #eef6ed;
      --muted: #40564c;
      --hero: #103d35;
      --danger-bg: #402723;
      --danger: #ff9b8e;
    }

    * {
      box-sizing: border-box;
    }

    body {
      margin: 0;
      background: var(--bg);
      color: var(--fg);
      font: 16px/1.5 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }

    header {
      max-width: 1500px;
      margin: 0 auto;
      padding: 20px clamp(20px, 5vw, 80px);
      border-bottom: 1px solid var(--muted);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
    }

    .brand {
      display: inline-block;
      padding: 4px 9px;
      border-radius: 8px;
      background: #fff;
      color: #dfa51e;
      font-family: Georgia, "Times New Roman", serif;
      font-size: 18px;
      font-weight: 800;
      line-height: 1.05;
      text-transform: uppercase;
    }

    main {
      max-width: 1500px;
      margin: 0 auto;
      padding: 38px clamp(20px, 5vw, 80px) 60px;
    }

    h1 {
      margin: 0 0 24px;
      font-size: clamp(48px, 7vw, 82px);
      letter-spacing: -0.065em;
      line-height: 1.08;
    }

    h2 {
      margin: 8px 0 18px;
      font-size: 25px;
      letter-spacing: -0.04em;
      line-height: 1.2;
    }

    button {
      padding: 13px 20px;
      border: 1px solid var(--muted);
      border-radius: 12px;
      background: var(--card);
      color: var(--fg);
      font: inherit;
      font-weight: 700;
      cursor: pointer;
      transition: transform 120ms ease, outline-color 120ms ease;
    }

    button:hover {
      transform: translateY(-1px);
    }

    button:focus-visible {
      outline: 3px solid #d9a72e;
      outline-offset: 2px;
    }

    button[aria-pressed="true"] {
      background: var(--accent);
      color: #282011;
    }

    .hero {
      min-height: 400px;
      margin-bottom: 20px;
      padding: clamp(24px, 3vw, 42px);
      border-radius: 24px;
      background: var(--hero);
      color: #f3faf3;
      display: flex;
      flex-direction: column;
    }

    .hero-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 18px;
    }

    .hero h2 {
      margin: 8px 0;
      font-size: 26px;
    }

    #fresh {
      text-align: right;
    }

    .reading {
      margin: 32px 0 auto;
      font-size: clamp(64px, 9vw, 104px);
      font-weight: 700;
      letter-spacing: -0.06em;
      line-height: 1;
    }

    #chart {
      display: block;
      width: 100%;
      height: 72px;
    }

    #stamp {
      margin: 10px 0 0;
      color: #d8e8df;
    }

    .grid {
      display: grid;
      grid-template-columns: 1fr 1.3fr;
      gap: 20px;
    }

    article {
      min-height: 250px;
      padding: clamp(24px, 3vw, 40px);
      border: 1px solid var(--muted);
      border-radius: 22px;
      background: var(--card);
    }

    .icon {
      color: #527067;
      font-size: 30px;
    }

    .actions {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }

    .modes {
      margin-bottom: 14px;
    }

    .stop {
      background: var(--danger-bg);
      color: var(--danger);
    }

    #message,
    #last {
      min-height: 24px;
      color: #527067;
    }

    @media (max-width: 760px) {
      header {
        padding: 16px 20px;
      }

      main {
        padding-top: 28px;
      }

      .grid {
        grid-template-columns: 1fr;
      }

      .hero {
        min-height: 340px;
      }

      .hero-top {
        align-items: flex-start;
        flex-direction: column;
      }

      #fresh {
        text-align: left;
      }
    }
  </style>
</head>

<body>
  <header>
     <div class="brand" aria-label="Skillicon Technologies">
      Skillicon<br>Technologies
    </div>
    <button id="theme" type="button">Dark mode</button>
  </header>

  <main>
    <h1>BenchLink</h1>

    <section class="hero">
      <div class="hero-top">
        <h2>Thermocouple temperature</h2>
        <span id="fresh">Waiting for readings</span>
      </div>

      <div class="reading">
        <span id="temp">—</span> °C
      </div>

      <canvas id="chart" aria-label="Recent temperature trend"></canvas>
      <p id="stamp">No samples received</p>
    </section>

    <div class="grid">
      <article>
        <span class="icon" aria-hidden="true">☼</span>
        <h2>LED control</h2>
        <div class="actions">
          <button type="button" data-action="ON">On</button>
          <button type="button" data-action="OFF">Off</button>
          <button type="button" data-action="BLINK">Blink</button>
        </div>
      </article>

      <article>
        <span class="icon" aria-hidden="true">⟳</span>
        <h2>Stepper motor</h2>

        <div class="actions modes" role="group" aria-label="Motion mode">
          <button id="half" type="button" aria-pressed="true">180° step</button>
          <button id="continuous" type="button" aria-pressed="false">Continuous</button>
        </div>

        <div class="actions">
          <button type="button" data-dir="CW">↻ Clockwise</button>
          <button type="button" data-dir="CCW">↺ Anticlockwise</button>
          <button class="stop" type="button" data-action="STOP">Stop</button>
        </div>
      </article>
    </div>

    <p id="message" role="status"></p>
    <p id="last"></p>
  </main>

  <script>
    const el = id => document.getElementById(id);

    function setTheme(value) {
      document.documentElement.dataset.theme = value;
      el("theme").textContent = value === "dark" ? "Light mode" : "Dark mode";
    }

    setTheme(
      localStorage.getItem("theme") ||
      (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")
    );

    el("theme").onclick = () => {
      const next = document.documentElement.dataset.theme === "dark"
        ? "light"
        : "dark";
      setTheme(next);
      localStorage.setItem("theme", next);
    };

    let continuous = false;

    function setMotionMode(isContinuous) {
      continuous = isContinuous;
      el("half").setAttribute("aria-pressed", String(!isContinuous));
      el("continuous").setAttribute("aria-pressed", String(isContinuous));
    }

    el("half").onclick = () => setMotionMode(false);
    el("continuous").onclick = () => setMotionMode(true);

    async function send(action) {
      try {
        const response = await fetch("/api/commands", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action })
        });

        el("message").textContent = response.ok
          ? action + " queued for the bench."
          : "Command request failed.";
      } catch {
        el("message").textContent =
          "Server unreachable. Check the last command before retrying.";
      }
    }

    document.querySelectorAll("[data-action], [data-dir]").forEach(button => {
      button.onclick = () => {
        const action = button.dataset.action ||
          (continuous ? "" : "HALF_") + button.dataset.dir;
        send(action);
      };
    });

    function plot(rows) {
      const canvas = el("chart");
      const width = canvas.width = Math.max(1, canvas.clientWidth * 2);
      const height = canvas.height = 144;
      const ctx = canvas.getContext("2d");

      ctx.clearRect(0, 0, width, height);
      if (!rows.length) return;

      const values = rows.map(row => row.value);
      const low = Math.min(...values);
      const high = Math.max(...values);

      ctx.strokeStyle = "#ffd166";
      ctx.lineWidth = 4;
      ctx.beginPath();

      values.forEach((value, index) => {
        const x = 4 + index * (width - 8) / Math.max(1, values.length - 1);
        const y = high === low
          ? height / 2
          : 8 + (high - value) * (height - 16) / (high - low);

        if (index === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });

      ctx.stroke();
    }

    async function refresh() {
      try {
        const response = await fetch("/api/bench");
        if (!response.ok) throw new Error("Request failed");

        const data = await response.json();
        const rows = data.samples;
        const latest = rows.length ? rows[rows.length - 1] : null;

        plot(rows);

        el("temp").textContent = latest
          ? Number(latest.value).toFixed(2)
          : "—";

        el("fresh").textContent = latest
          ? (Date.now() - Date.parse(latest.stamp) < 30000
              ? "Receiving data"
              : "Reading is stale")
          : "Waiting for readings";

        el("stamp").textContent = latest
          ? "Last sample " + new Date(latest.stamp).toLocaleTimeString() +
            " · " + rows.length + " recent samples"
          : "No samples received";

        el("last").textContent = data.last
          ? "Latest command · " + data.last.action + " · " + data.last.status
          : "";
      } catch {
        el("fresh").textContent = "Server unavailable";
      } finally {
        setTimeout(refresh, 2000);
      }
    }

    refresh();
  </script>
</body>
</html>
"""
