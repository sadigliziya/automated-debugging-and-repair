# Reproducible environment for the APR framework.
#
# Pinned to ubuntu:24.04 because that is the grading environment. Two things
# about that image drive the steps below:
#
#   1. It ships no Python interpreter at all (not even python3).
#   2. Its system Python is marked "externally managed" (PEP 668), so pip
#      refuses to install into it. We therefore build a virtualenv.
#
# Dependencies are installed from pyproject.toml rather than named here, so
# later assignments only ever need to edit pyproject.toml.

FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

# git is only needed for real-mode BugsInPy checkouts; harmless otherwise.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        python3 \
        python3-venv \
        python3-dev \
        build-essential \
        dos2unix \
        git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY . /app

# Build the venv and put it first on PATH, so `python` and `pip` resolve to it
# for the rest of the build and at run time.
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Editable install with the real fault-localization and test dependencies.
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -e ".[dev,fauxpy,llm]"

# Real project suites include permission-sensitive tests.  Running as an
# ordinary user matches a normal developer/grader environment and prevents a
# root container from turning deliberately uncreatable paths into successes.
RUN useradd --create-home --uid 10001 apr && \
    chown -R apr:apr /app /opt/venv
USER apr

CMD ["python", "-m", "apr_framework", "--help"]
