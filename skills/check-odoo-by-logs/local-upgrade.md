# Local upgrade of a test database: recipe and gotchas

One major step per run, on a copy (`createdb -T <db> <db>_b` first, to test the fix on an untouched copy):

```bash
odev run -V <Y> <db> -u all --stop-after-init --log-level=info \
    --upgrade-path=$HOME/Dev/upgrade-util/src,$HOME/Dev/upgrade/migrations[,<fix folder>] \
    > <scratch folder>/up.log 2>&1
```

- Gradual context of the platform: prefix `ODOO_UPG_DB_SOURCE_VERSION=<src> ODOO_UPG_DB_TARGET_VERSION=<tgt>` to
  `odev run` (drives `util.once`).
- Version-gated scripts (majorless folders like `2.2`, `util.version_between`) only run when the installed version is
  older: set `ir_module_module.latest_version` to an older value before the run to trigger them.
- Each odev virtualenv (`~/odev/virtualenvs/<ver>`) has its own pip-installed `odoo_upgrade` (upgrade-util) in
  site-packages; it comes first in `odoo.upgrade.__path__`, so a stale copy shadows `~/Dev/upgrade-util/src` (error:
  `get_index_on() got an unexpected keyword argument 'exact_match'`). Fix:
  `<venv>/bin/pip install -U --force-reinstall --no-deps "odoo_upgrade @ git+https://github.com/odoo/upgrade-util@master"`.
- `dispatch_by_dbuuid` reads `database.uuid` / `origin.database.uuid`; a test database has its own uuid, so insert
  `origin.database.uuid` to test a fix of the shared `M8888-yyyy` folder.
- `base/0.0.0/pre-10-create-idx-fk` does `cr.commit()`, so a failed run still persists earlier pre-script changes:
  restart from the copy, not from the half-upgraded database.
- Missing `xmlsec` / `lxml & xmlsec libxml2 library version mismatch` in a venv:
  `<venv>/bin/pip install --force-reinstall --no-binary lxml,xmlsec lxml==<pinned version> xmlsec` (both built on the
  system libxml2).
- `odev shell --script` prints nothing of the script: run test code with the venv's
  `odoo-bin shell -d <db> ... < script.py` (see SKILL.md Step 3).
