from os_ken import cfg, log
from os_ken.base.app_manager import AppManager
from os_ken.controller import ofp_handler
from os_ken.topology import switches


if __name__ == '__main__':
    cfg.CONF()
    log.init_log()
    AppManager.run_apps(['simple_switch_luis', 'experiment_api',
                         switches.__name__, ofp_handler.__name__])
