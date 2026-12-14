#!/bin/bash
set -euo pipefail

python -m pip install -r requirements.txt \
    'pandas==3.1.2' 'numpy==2.5.5' 'scikit-learn==1.6.0' ipykernel \
    astral pandasql requests-cache retry-requests openpyxl holidays \
    requests-ratelimiter seaborn scipy openmeteo_requests urllib3
python -m ipykernel install --user --name=python3
