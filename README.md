# ZX OM FF — Esports Tournament Platform (Reward Points Edition)
**CREATED BY ZX OM FF**

Mobile-first esports tournament platform using free reward points (`PTS`) only.

## Termux Setup
```bash
unzip -o ZX_OM_FF_PREMIUM-v2.zip
cd ZX_OM_FF_PREMIUM
cp .env.example .env
python -m py_compile app.py models.py config.py tests/test_app.py
pytest -q
python app.py
```
