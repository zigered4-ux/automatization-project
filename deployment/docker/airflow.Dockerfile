FROM apache/airflow:slim-3.4.0-python3.12
USER root
# Let APT select the newest OpenSSL packages from DHI or Debian Security.
RUN printf '%s\n' 'Package: libssl3t64 openssl openssl-provider-legacy' \
    'Pin: origin "dhi.io"' 'Pin-Priority: 500' > /etc/apt/preferences.d/credit-openssl \
    && apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
# DHI's status fragments describe the base layer before the apt upgrade.
RUN python - <<'PY'
from pathlib import Path
from shutil import rmtree


def packages(contents):
    result = set()
    for block in contents.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines()
                      if line.startswith(("Package: ", "Architecture: ")))
        if "Package" in fields:
            result.add((fields["Package"], fields["Architecture"]))
    return result


fragments = Path("/var/lib/dpkg/status.d")
if fragments.is_dir():
    installed = packages(fragments.with_name("status").read_text())
    inherited = set().union(*(packages(path.read_text()) for path in fragments.iterdir() if path.is_file()))
    if missing := inherited - installed:
        raise SystemExit(f"DHI package metadata missing from dpkg status: {sorted(missing)}")
    rmtree(fragments)
PY
USER airflow
RUN pip install --no-cache-dir "apache-airflow[statsd]==3.4.0" apache-airflow-providers-cncf-kubernetes apache-airflow-providers-postgres apache-airflow-providers-fab --constraint "${HOME}/constraints.txt"
RUN pip install --no-cache-dir dnspython==2.9.2 && pip check
COPY scripts/orchestration/retraining_dag.py /opt/airflow/dags/retraining_dag.py

# DAGs use the providers installed above. Keep pip and its vendored libraries out of runtime.
RUN python -m pip uninstall -y pip
USER root
RUN apt-get purge -y python3-pip
USER airflow
