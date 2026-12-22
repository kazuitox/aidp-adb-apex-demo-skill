"""デモ構築 CLI。リポジトリのルートで実行する。"""

import argparse
import json
import os
from pathlib import Path

from pipeline.spec import ROOT, adapter, specification


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["spec", "local", "notebook", "doctor", "plan", "apply", "inspect-ai", "inspect-catalog", "catalog-setup", "load-history", "probe-copy", "cleanup-copy", "recover-copy", "stop-spark", "verify-db", "run", "resume", "status", "destroy-plan", "destroy"],
    )
    parser.add_argument("--approve", help="利用者が承認した plan または destroy-plan の承認コード")
    parser.add_argument("--spec", default=str(ROOT / "specs/renewal.json"))
    parser.add_argument("--env", default=str(ROOT / "env/oci.json"))
    parser.add_argument("--scenario", default="baseline")
    parser.add_argument("--state", type=Path, default=Path.home() / ".local/state/aidp-demo")
    args = parser.parse_args()
    os.umask(0o077)
    spec = specification(args.spec)
    business = adapter(spec["template"])
    if args.action in ("local", "run", "notebook") and args.scenario not in business.SCENARIOS:
        parser.error("シナリオは " + ", ".join(business.SCENARIOS))
    if args.action == "spec":
        result = spec
    elif args.action == "notebook":
        result = business.preview(spec, args.scenario, args.state.resolve() / "preview" / spec["template"] / args.scenario)
    elif args.action == "doctor":
        from pipeline.preflight import inspect
        from pipeline.spec import read

        result = inspect(read(args.env))
    elif args.action == "local":
        from pyspark.sql import SparkSession

        spark = (
            SparkSession.builder.master("local[2]")
            .appName("AIDP demo")
            .config("spark.sql.shuffle.partitions", 2)
            .config("spark.ui.enabled", "false")
            .getOrCreate()
        )
        try:
            result = business.local_run(spec, args.scenario, args.state.resolve() / "local", spark)
        finally:
            spark.stop()
        from pipeline.slides import write_slides

        path = args.state.resolve() / "local" / result["snapshot"] / "slides.html"
        result["slides"] = write_slides(path, spec, args.scenario, result)
    else:
        from pipeline.cloud import execute

        result = execute(args, spec)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
