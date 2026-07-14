#!/usr/bin/env python3
"""
Generate realistic SOC security-event data for the cybersecurity analytics mode.

Simulates a messy SIEM/EDR export with:
  * severity mix (mostly medium/low, occasional critical spikes)
  * failed-login spikes, malware, phishing, privilege escalation, vuln findings
  * hosts, users, source IPs, countries, open/closed status
  * weekend quieter volume + occasional anomaly days

Usage:
  python scripts/generate_security_data.py --rows 4000
"""
import argparse
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

EVENT_TYPES = [
    ("Failed Login", 0.28, "High"),
    ("Brute Force Attempt", 0.08, "Critical"),
    ("Malware Detected", 0.07, "Critical"),
    ("Phishing Click", 0.10, "High"),
    ("Suspicious Outbound", 0.09, "High"),
    ("Privilege Escalation", 0.04, "Critical"),
    ("Vulnerability Scan Finding", 0.12, "Medium"),
    ("Firewall Deny", 0.10, "Low"),
    ("Policy Violation", 0.05, "Medium"),
    ("MFA Bypass Attempt", 0.03, "Critical"),
    ("Data Exfiltration Alert", 0.02, "Critical"),
    ("Port Scan", 0.02, "Medium"),
]
HOSTS = [f"srv-{d}-{i:02d}" for d in ("web", "db", "app", "dc", "vpn")
         for i in range(1, 6)]
USERS = [f"user{i:03d}" for i in range(1, 80)] + ["admin", "svc_backup", "svc_etl"]
COUNTRIES = ["US", "US", "US", "GB", "DE", "IN", "CN", "RU", "BR", "NL", "SG", "Unknown"]
ACTIONS = ["blocked", "allowed", "alert", "quarantined", "failed", "denied"]
STATUSES = ["open", "open", "investigating", "closed", "closed", "closed", "new"]
SEVERITIES = ["Critical", "High", "Medium", "Low", "Info"]


def _rand_ip(attacker: bool = False) -> str:
    if attacker and random.random() < 0.4:
        # recycled attacker pools for interesting concentration
        return random.choice(["185.220.101.45", "45.33.32.156", "103.27.238.91",
                              "91.219.237.220", "194.165.16.73"])
    return ".".join(str(random.randint(1, 254)) for _ in range(4))


def _pick_event():
    r = random.random()
    acc = 0.0
    for name, w, default_sev in EVENT_TYPES:
        acc += w
        if r <= acc:
            return name, default_sev
    return EVENT_TYPES[-1][0], EVENT_TYPES[-1][2]


def generate(n_rows: int, start: datetime):
    rows = []
    # pre-plan a few anomaly spike days
    spike_days = {start + timedelta(days=d) for d in
                  random.sample(range(10, 80), k=4)}

    for i in range(1, n_rows + 1):
        day_offset = int(np.clip(np.random.exponential(25), 0, 89))
        day = start + timedelta(days=day_offset)
        # quieter weekends
        hour_w = [1]*6 + [2]*2 + [4]*8 + [3]*4 + [2]*4  # night quieter
        if day.weekday() >= 5:
            hour_w = [1]*24
        if day.date() in {d.date() for d in spike_days}:
            hour_w = [h * 3 for h in hour_w]
        hour = random.choices(range(24), weights=hour_w, k=1)[0]
        ts = day.replace(hour=hour, minute=random.randint(0, 59),
                         second=random.randint(0, 59))

        etype, base_sev = _pick_event()
        # inject severity noise (SOC analysts disagree / reclassify)
        if random.random() < 0.12:
            sev = random.choice(SEVERITIES)
        else:
            sev = base_sev
        if random.random() < 0.03:
            sev = sev.lower()  # dirty casing

        attackish = etype in ("Brute Force Attempt", "Malware Detected",
                              "Data Exfiltration Alert", "Privilege Escalation")
        row = {
            "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
            "alert_id": f"ALT-{i:06d}",
            "severity": sev,
            "alert_type": etype,
            "src_ip": _rand_ip(attacker=attackish),
            "dst_ip": _rand_ip(False),
            "username": random.choice(USERS),
            "hostname": random.choice(HOSTS),
            "status": random.choice(STATUSES),
            "action": random.choice(ACTIONS),
            "country": random.choice(COUNTRIES),
            "cvss_score": "" if random.random() < 0.55 else round(random.uniform(2, 9.8), 1),
        }
        # dirty bits
        if random.random() < 0.04:
            row["username"] = ""
        if random.random() < 0.03:
            row["src_ip"] = ""
        rows.append(row)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=4000)
    ap.add_argument("--out", default="data/raw/security_events_raw.csv")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    random.seed(args.seed)
    np.random.seed(args.seed)

    rows = generate(args.rows, datetime(2024, 10, 1))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} security events to {args.out}")


if __name__ == "__main__":
    main()
