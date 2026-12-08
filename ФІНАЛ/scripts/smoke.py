import argparse
import json
import sys
import time
import uuid

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description="Димова перевірка розгорнутого SignalCheck")
    parser.add_argument("base_url")
    parser.add_argument("--demo-token")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    headers = {"X-Demo-Token": args.demo_token} if args.demo_token else {}

    checks: list[tuple[str, bool, str]] = []
    try:
        health = httpx.get(f"{base}/api/health", timeout=10)
        health_ok = health.status_code == 200
        health_json = health.json()
        checks.append(("health", health_ok, f"HTTP {health.status_code}"))
        ready = health_json.get("extra", {}).get("ready") == "true"
        checks.append(("ready", ready, str(ready)))

        homepage = httpx.get(base, timeout=10)
        checks.append(("homepage", homepage.status_code == 200, f"HTTP {homepage.status_code}"))

        version = httpx.get(f"{base}/api/version", timeout=10)
        checks.append(("version", version.status_code == 200, f"HTTP {version.status_code}"))

        if args.demo_token:
            probe_path = f"{base}/api/jobs/smoke-auth-probe"
            unauthorized = httpx.get(probe_path, timeout=10)
            checks.append(
                (
                    "unauthorized-401",
                    unauthorized.status_code == 401,
                    f"HTTP {unauthorized.status_code}",
                )
            )
            authorized = httpx.get(probe_path, headers=headers, timeout=10)
            checks.append(
                (
                    "authorized-token",
                    authorized.status_code == 404,
                    f"HTTP {authorized.status_code}",
                )
            )

        invalid = httpx.post(
            f"{base}/api/analyze",
            json={"text": " "},
            headers=headers,
            timeout=10,
        )
        checks.append(("invalid-422", invalid.status_code == 422, f"HTTP {invalid.status_code}"))

        baseline = httpx.post(
            f"{base}/api/analyze/baseline",
            json={"text": "Терміново надішліть одноразовий код із SMS."},
            timeout=10,
        )
        checks.append(("baseline", baseline.status_code == 200, f"HTTP {baseline.status_code}"))

        job = httpx.post(
            f"{base}/api/jobs",
            headers={
                **headers,
                "Idempotency-Key": f"smoke-{uuid.uuid4().hex}",
                "Content-Type": "application/json",
            },
            json={"text": "Терміново надішліть одноразовий код із SMS."},
            timeout=10,
        )
        job_ok = job.status_code == 202
        checks.append(("job-created", job_ok, f"HTTP {job.status_code}"))
        if job_ok:
            job_id = job.json()["id"]
            terminal = None
            for _ in range(90):
                current = httpx.get(
                    f"{base}/api/jobs/{job_id}",
                    headers=headers,
                    timeout=10,
                )
                if current.status_code == 200:
                    terminal = current.json()
                    if terminal["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                time.sleep(1)
            checks.append(
                (
                    "job-succeeded",
                    terminal is not None
                    and terminal["status"] == "succeeded"
                    and terminal.get("result") is not None,
                    terminal["status"] if terminal else "no-state",
                ),
            )
    except (httpx.HTTPError, ValueError, KeyError) as error:
        checks.append(("smoke-error", False, type(error).__name__))

    print(json.dumps([{"name": name, "pass": passed, "detail": detail} for name, passed, detail in checks], ensure_ascii=False, indent=2))
    return 0 if all(passed for _, passed, _ in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
