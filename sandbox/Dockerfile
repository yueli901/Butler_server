FROM python:3.11-slim

# Minimal OS deps for matplotlib/scipy
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc g++ && \
    rm -rf /var/lib/apt/lists/*

# Install Python packages (all at build time, never at runtime)
RUN pip install --no-cache-dir \
    pandas \
    numpy \
    scipy \
    scikit-learn \
    matplotlib \
    seaborn \
    statsmodels \
    pyarrow \
    fastparquet \
    openpyxl \
    pydantic \
    python-dateutil

# Remove build-only deps
RUN apt-get purge -y gcc g++ && apt-get autoremove -y

# Non-root user
RUN useradd -m -s /bin/bash sandbox
USER sandbox

WORKDIR /sandbox

# Copy entry script
COPY --chown=sandbox:sandbox run_task.py /sandbox/run_task.py

ENTRYPOINT ["python", "/sandbox/run_task.py"]
