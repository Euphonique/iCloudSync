SPK_NAME = icloudsync
SPK_VERS = 1.0.4
SPK_REV  = 1
SPK_ICON = src/PACKAGE_ICON.PNG

DEPENDS  = cross/heif-convert

UNSUPPORTED_ARCHS = $(OLD_PPC_ARCHS) $(ARMv5_ARCHS)

MAINTAINER     = Pascal Pagel
DESCRIPTION    = Automatically mirrors your iCloud photo library to a Synology NAS. Supports multi-account setups, incremental sync, album selection, HEIC conversion, and scheduled operation.
DISPLAY_NAME   = iCloud Sync
CHANGELOG      = Security fix for photo downloads, same-name photos, Immich retries, Shared Library of others, fewer ransomware false alarms.

HOMEPAGE   = https://github.com/Euphonique/iCloudSync
LICENSE    = MIT

REQUIRED_MIN_DSM = 7.2
SERVICE_USER     = auto
STARTABLE        = yes
SERVICE_SETUP    = src/service-setup.sh

DSM_UI_DIR = app


PRE_COPY_TARGET = icloudsync_extra_install

include ../../mk/spksrc.spk.mk

.PHONY: icloudsync_extra_install
icloudsync_extra_install:
	@$(MSG) Installing iCloudSync application files
	@install -d -m 755 $(STAGING_INSTALL_PREFIX)/bin
	@install -d -m 755 $(STAGING_INSTALL_PREFIX)/lib
	@install -d -m 755 $(STAGING_INSTALL_PREFIX)/app
	@# Python application scripts
	@install -m 755 src/bin/scheduler.py $(STAGING_INSTALL_PREFIX)/bin/
	@install -m 755 src/bin/sync_runner.py $(STAGING_INSTALL_PREFIX)/bin/
	@install -m 755 src/bin/move_runner.py $(STAGING_INSTALL_PREFIX)/bin/
	@install -m 755 src/bin/drive_runner.py $(STAGING_INSTALL_PREFIX)/bin/
	@install -m 755 src/bin/check_runner.py $(STAGING_INSTALL_PREFIX)/bin/
	@install -m 755 src/bin/free_runner.py $(STAGING_INSTALL_PREFIX)/bin/
	@# Python library modules
	@cp -R src/lib/*.py $(STAGING_INSTALL_PREFIX)/lib/
	@cp -R src/lib/handlers $(STAGING_INSTALL_PREFIX)/lib/
	@cp -R src/lib/vendor $(STAGING_INSTALL_PREFIX)/lib/
	@cp -R src/app/* $(STAGING_INSTALL_PREFIX)/app/
	@# DSM configuration
	@install -d -m 755 $(STAGING_INSTALL_PREFIX)/conf
	@cp src/conf/privilege $(STAGING_INSTALL_PREFIX)/conf/
	@cp src/conf/resource $(STAGING_INSTALL_PREFIX)/conf/
