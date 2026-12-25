import logging

from . import config, db, radarr, sonarr, watch, web


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log = logging.getLogger("main")
    db.conn()
    if not config.LIST_KEY:
        log.warning("LIST_KEY isn't set, so the Sonarr/Radarr lists are switched off. "
                    "Set it to a long random string (e.g. openssl rand -hex 24).")
    web.serve()
    try:
        cfg = sonarr._api("GET", "/config/importlist")
        if cfg.get("listSyncLevel") != "disabled":
            log.warning("Sonarr 'Clean Library Level' is %s; list changes could remove shows!",
                        cfg.get("listSyncLevel"))
        sonarr.ensure_import_lists()
    except Exception:
        log.exception("Sonarr import list setup failed (will keep running)")
    if radarr.enabled():
        try:
            cfg = radarr._api("GET", "/config/importlist")
            if cfg.get("listSyncLevel") != "disabled":
                log.warning("Radarr 'Clean Library Level' is %s; list changes could remove movies!",
                            cfg.get("listSyncLevel"))
            radarr.ensure_import_lists()
        except Exception:
            log.exception("Radarr import list setup failed (will keep running)")
    log.info("Starting loop (dry run: %s)", config.DRY_RUN)
    watch.run_forever()


if __name__ == "__main__":
    main()
