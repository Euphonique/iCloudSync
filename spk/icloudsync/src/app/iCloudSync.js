// ============================================================
// iCloud Sync — DSM 7.2 Native App
// ============================================================

// Ensure namespace exists before helpers hang off it.
Ext.ns("SYNO.SDS.iCloudSync");

// i18n helper. Resolves a "section:key" via DSM's preloaded texts, falling
// back to the key itself so broken lookups surface visibly. `args` (array)
// is interpolated into {0}, {1}, ... placeholders after lookup.
SYNO.SDS.iCloudSync._T = function (key, args) {
    var idx = key.indexOf(":");
    var section = idx > 0 ? key.substring(0, idx) : "";
    var subkey = idx > 0 ? key.substring(idx + 1) : key;
    var txt = key;
    try {
        if (typeof _TT === "function") {
            var r = _TT("SYNO.SDS.iCloudSync.Instance", section, subkey);
            if (r && r !== subkey && r !== key && r !== "") txt = r;
        } else if (typeof _T === "function") {
            var r2 = _T(section, subkey);
            if (r2 && r2 !== subkey && r2 !== key && r2 !== "") txt = r2;
        }
    } catch (e) {}
    if (!args || !args.length) return txt;
    return txt.replace(/\{(\d+)\}/g, function (m, i) {
        return args[+i] !== undefined ? args[+i] : m;
    });
};

// DSM 7-native modal built from SYNO.ux primitives. SYNO.SDS.MessageBox
// is unreliable across DSM versions and falling back to bare Ext.MessageBox
// produces an unstyled dialog, so we always render our own SYNO.ux.Window.
//
// `level`: "info" (default) | "error" | "question"
// `buttons`: array of { text, primary?, choice } -- the choice value is
//   passed back to onClick. Defaults to a single OK button.
SYNO.SDS.iCloudSync._showDialog = function (opts) {
    var level = opts.level || "info";
    var iconColor = level === "error" ? "#d9534f"
                  : level === "question" ? "#057feb"
                  : "#5bc0de";
    var iconChar  = level === "error" ? "\u26a0"
                  : level === "question" ? "?"
                  : "i";

    // "warning": red triangle, for steps that delete data
    var iconHtml = level === "warning"
        ? '<svg width="38" height="36" viewBox="0 0 38 36"><path d="M19 2 L36.5 33 H1.5 Z" fill="#e04040" ' +
          'stroke="#e04040" stroke-width="3" stroke-linejoin="round"/><rect x="17.2" y="12" width="3.6" height="11" ' +
          'rx="1.8" fill="#fff"/><circle cx="19" cy="28" r="2.1" fill="#fff"/></svg>'
        : '<div style="width:36px;height:36px;border-radius:50%;background:' + iconColor +
          ';color:#fff;font-size:22px;line-height:36px;text-align:center;font-weight:bold;">' +
          iconChar + '</div>';
    var bodyHtml =
        '<table style="width:100%;border-collapse:collapse;">' +
        '<tr><td style="vertical-align:top;width:48px;padding:4px 12px 4px 4px;">' +
        iconHtml +
        '</td><td style="vertical-align:top;padding:4px 0 0 0;font-size:13px;line-height:1.45;">' +
        opts.msg + '</td></tr></table>';

    var win;
    var btnDefs = (opts.buttons && opts.buttons.length) ? opts.buttons
                : [{ text: SYNO.SDS.iCloudSync._T("common:ok"), primary: true, choice: "ok" }];
    var btnItems = btnDefs.map(function (b) {
        return new SYNO.ux.Button({
            text: b.text,
            // danger: red button for the step that deletes data
            btnStyle: b.danger ? "red" : b.primary ? "blue" : "",
            handler: function () {
                win.close();
                if (opts.onClick) opts.onClick(b.choice);
            }
        });
    });

    var WinCls = (window.SYNO && SYNO.SDS && SYNO.SDS.ModalWindow) ? SYNO.SDS.ModalWindow
               : (window.SYNO && SYNO.ux && SYNO.ux.Window) ? SYNO.ux.Window
               : Ext.Window;
    win = new WinCls({
        title: opts.title || "",
        modal: true,
        width: opts.width || 440,
        height: opts.height || 220,
        resizable: false,
        layout: "fit",
        items: [{
            xtype: "panel",
            border: false,
            bodyStyle: "padding:18px 20px;background:#fff;",
            html: bodyHtml
        }],
        // Buttons 20 px from the right and bottom edge, like the text's
        // padding (the toolbar alone leaves 9 px right, 3 px bottom)
        fbar: { items: btnItems, style: "padding: 0 11px 17px 0;" }
    });
    win.show();
    return win;
};

// One-line text input in the same style (e.g. "Rename"). cb(value) on OK.
SYNO.SDS.iCloudSync._prompt = function (opts, cb) {
    var T = SYNO.SDS.iCloudSync._T, win;
    var field = new SYNO.ux.TextField({ value: opts.value || "", anchor: "100%", hideLabel: true,
        listeners: { specialkey: function (f, e) { if (e.getKey() === e.ENTER) ok(); } } });
    var ok = function () {
        var v = (field.getValue() || "").trim();
        if (!v) return;
        win.close();
        cb(v);
    };
    var WinCls = (window.SYNO && SYNO.SDS && SYNO.SDS.ModalWindow) ? SYNO.SDS.ModalWindow : SYNO.ux.Window;
    win = new WinCls({
        title: opts.title || "", modal: true, width: opts.width || 460, height: 190, resizable: false,
        layout: "fit",
        items: [{ xtype: "form", border: false, bodyStyle: "padding: 18px 20px; background: #fff;",
                  items: [{ xtype: "displayfield", hideLabel: true, value: opts.label || "" }, field] }],
        fbar: { style: "padding: 0 11px 17px 0;", items: [
            new SYNO.ux.Button({ text: T("common:cancel"), handler: function () { win.close(); } }),
            new SYNO.ux.Button({ text: opts.okText || T("common:ok"), btnStyle: "blue", handler: ok })
        ]}
    });
    win.show();
    // Select the name without its extension, like Finder/File Station
    setTimeout(function () {
        field.focus();
        var dom = field.getEl() && field.getEl().dom, v = field.getValue(), dot = v.lastIndexOf(".");
        if (dom && dom.setSelectionRange) dom.setSelectionRange(0, dot > 0 ? dot : v.length);
    }, 200);
};

// Convenience: simple OK alert. `msg` may contain HTML (e.g. <br>) -- the
// caller is responsible for encoding any user-supplied content.
SYNO.SDS.iCloudSync._showMsg = function (title, msg, level) {
    SYNO.SDS.iCloudSync._showDialog({
        title: title,
        msg: String(msg || ""),
        level: level === "error" ? "error" : "info"
    });
};

// Date of a sync as shown on the status pages (unix seconds)
SYNO.SDS.iCloudSync.fmtDate = function (ts) {
    if (!ts || ts <= 0) return "—";
    var d = new Date(ts * 1000);
    // Always two digits for day and month: 03.08.2026 14:05
    return d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" }) + " " +
        d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
};

// "in 5 min" / "in 2 h 10 min" / a date, for the next scheduled run
SYNO.SDS.iCloudSync.whenText = function (ts) {
    var T = SYNO.SDS.iCloudSync._T;
    var diff = ts - Math.floor(Date.now() / 1000);
    if (diff <= 60) return T("overview:timing_soon");
    if (diff < 3600) return T("overview:timing_minutes", [Math.round(diff / 60)]);
    if (diff < 86400) return T("overview:timing_hours", [Math.floor(diff / 3600), Math.round((diff % 3600) / 60)]);
    return SYNO.SDS.iCloudSync.fmtDate(ts);
};

// Status-card progress bar, as on the photo status page
// A backend message in the user's language: the backend sends a key and
// its arguments for every message a user can see (lib/messages.py); an
// unknown one (e.g. a raw error from Apple) is shown as it is. Plain text.
SYNO.SDS.iCloudSync.errText = function (key, args, fallback) {
    if (key) {
        var t = SYNO.SDS.iCloudSync._T("errors:" + key, args || []);
        if (t.indexOf("errors:") !== 0) return t;
    }
    return fallback || "";
};

// Translated warnings of a sync run (progress.warnings_keyed)
SYNO.SDS.iCloudSync.warnTexts = function (data) {
    var list = data.warnings_keyed || (data.warnings || []).map(function (w) { return { text: w }; });
    return list.map(function (w) { return SYNO.SDS.iCloudSync.errText(w.key, w.args, w.text); });
};

SYNO.SDS.iCloudSync.progressHtml = function (pct, text) {
    return '<div style="margin:8px 0;">' +
        '<div style="background:#e5e7eb;border-radius:4px;height:8px;overflow:hidden;">' +
        '<div style="background:#2a84ff;height:100%;width:' + pct + '%;transition:width .3s;"></div></div>' +
        '<div style="font-size:12px;color:#888;margin-top:4px;">' + text + '</div></div>';
};

// Photo sync interval (hours, 0 = manual) as shown in the settings
SYNO.SDS.iCloudSync.intervalText = function (hours) {
    var T = SYNO.SDS.iCloudSync._T;
    var keys = { 0: "interval_manual", 1: "interval_hourly", 3: "interval_3h", 6: "interval_6h",
                 12: "interval_12h", 24: "interval_daily" };
    if (hours === undefined || hours === null) return "—";
    return keys[hours] ? T("settings:" + keys[hours]) : hours + " h";
};

// --- Write access to a target folder ---
// The package user needs read/write on the share. Its own scripts cannot
// grant that (they do not run as root), but the DSM admin using this app
// can: the same API call Control Panel › Shared Folder › Permissions makes.

SYNO.SDS.iCloudSync.dsmUser = function () {
    try { var u = _S("user"); if (u) return u; } catch (e) {}
    return "";
};

SYNO.SDS.iCloudSync.grantShare = function (share, cb) {
    Ext.Ajax.request({
        url: "/webapi/entry.cgi",
        method: "POST",
        headers: { "X-SYNO-TOKEN": SYNO.SDS.iCloudSync.synoToken() },
        params: {
            api: "SYNO.Core.Share.Permission", version: 1, method: "set",
            name: Ext.encode(share),
            user_group_type: Ext.encode("system"),
            permissions: Ext.encode([{ name: "iCloudSync", is_readonly: false, is_writable: true,
                                       is_deny: false, is_custom: false }])
        },
        success: function (r) {
            var ok = false;
            try { ok = !!Ext.decode(r.responseText).success; } catch (e) {}
            cb(ok);
        },
        failure: function () { cb(false); }
    });
};

// The folder chooser returns DSM's virtual path (/home/x, /usbshare1/x).
// File Station knows where that really is (/volume1/homes/<user>/x,
// /volumeUSB1/usbshare/x), so the backend never has to guess. cb(path)
// gets the virtual path back if the lookup fails.
SYNO.SDS.iCloudSync.realPath = function (path, cb) {
    if (!path || /^\/volume/.test(path)) return cb(path);
    Ext.Ajax.request({
        url: "/webapi/entry.cgi",
        method: "POST",
        headers: { "X-SYNO-TOKEN": SYNO.SDS.iCloudSync.synoToken() },
        params: { api: "SYNO.FileStation.List", version: 2, method: "getinfo",
                  path: Ext.encode([path]), additional: Ext.encode(["real_path"]) },
        success: function (r) {
            var real = "";
            try {
                var f = Ext.decode(r.responseText).data.files[0];
                if (!f.code) real = f.additional.real_path;
            } catch (e) {}
            cb(real || path);
        },
        failure: function () { cb(path); }
    });
};

// Gives the package user read/write on exactly one folder, creating it
// first if needed — with the DSM user's own session, as File Station's
// Properties › Permission does (SYNO.Core.ACL wants the real path in
// file_path/files and File Station's path in dirPaths). Inherited rules
// stay; cb(ok).
SYNO.SDS.iCloudSync.grantFolder = function (data, cb) {
    var real = data.real_path, fs = data.fs_path;
    var cut = fs.lastIndexOf("/"), parent = cut > 0 ? fs.substr(0, cut) : "/", name = fs.substr(cut + 1);
    var api = function (apiName, method, version, params, next) {
        SYNO.API.Request({ api: apiName, method: method, version: version, params: params,
            callback: function (ok, res) { next(ok, res || {}); } });
    };
    api("SYNO.FileStation.CreateFolder", "create", 2, { folder_path: [parent], name: [name], force_parent: true }, function () {
        // (an existing folder makes create fail — fine, it is there)
        api("SYNO.Core.ACL", "get", 1, { type: "all", file_path: real, include_noname_rules: true }, function (ok, res) {
            if (!ok) return cb(false);
            var own = (res.acl || []).filter(function (r) { return r.level === 0; });
            if (own.some(function (r) { return r.owner_type === "user" && r.owner_name === "iCloudSync"; })) return cb(true);
            var perm = {};
            ["append_data", "delete", "delete_sub", "exe_file", "read_attr", "read_data", "read_ext_attr",
             "read_perm", "write_attr", "write_data", "write_ext_attr"].forEach(function (k) { perm[k] = true; });
            perm.change_perm = false;
            perm.take_ownership = false;
            var rules = own.map(function (r) {
                return { owner_type: r.owner_type, owner_name: r.owner_name, owner_id: r.owner_id,
                         permission_type: r.permission_type, permission: r.permission, inherit: r.inherit };
            });
            var rule = { owner_type: "user", owner_name: "iCloudSync", permission_type: "allow", permission: perm,
                         inherit: { all_descendants: true, child_files: true, child_folders: true, this_folder: true } };
            if (data.pkg_uid !== null && data.pkg_uid !== undefined) rule.owner_id = data.pkg_uid;
            rules.push(rule);
            api("SYNO.Core.ACL", "set", 1, { file_path: real, files: real, dirPaths: fs, change_acl: true,
                                             inherited: true, rules: rules }, function (ok2, task) {
                if (!ok2 || !task.task_id) return cb(false);
                var tries = 0;
                var poll = function () {
                    api("SYNO.Core.ACL", "status", 1, { task_id: task.task_id }, function (ok3, st) {
                        if (ok3 && st.finished) return cb(true);
                        if (++tries > 15) return cb(false);
                        setTimeout(poll, 1000);
                    });
                };
                poll();
            });
        });
    });
};

SYNO.SDS.iCloudSync.showNotWritable = function (path, data) {
    var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode;
    SYNO.SDS.iCloudSync._showDialog({
        title: T("settings:path_not_writable_title"),
        msg: data && data.no_acl_fs
            ? T("settings:path_not_writable_no_acl", [enc(path), enc(data.fstype || "?")])
            : !(SYNO.SDS.iCloudSync._activeAppWin || {}).isAdmin
                ? T("settings:path_not_writable_ask_admin", [enc(path)])
                : T("settings:path_not_writable_acl", [enc(path)]),
        level: "error", width: 560, height: 320
    });
};

// Check a target folder; if the package user cannot write there, grant it
// access to the share and check again. Explains the manual way only if
// that fails too (not an admin, or a drive without permissions like exFAT).
// cb(ok) is optional.
SYNO.SDS.iCloudSync.ensureWritable = function (appWin, path, cb) {
    cb = cb || function () {};
    if (!path) return cb(false);
    var check = function (next) {
        appWin.apiRequest("config", { action: "validate_path", path: path,
                                      dsm_user: SYNO.SDS.iCloudSync.dsmUser() }, function (ok, data) {
            next(ok && data ? data : null);
        });
    };
    check(function (data) {
        if (!data) return cb(false);
        if (data.writable) return cb(true);
        if (data.no_permission) {
            // The DSM user may not write there themselves
            SYNO.SDS.iCloudSync._showMsg(SYNO.SDS.iCloudSync._T("settings:path_not_writable_title"),
                SYNO.SDS.iCloudSync._T("settings:no_permission", [Ext.util.Format.htmlEncode(path)]), "error");
            return cb(false);
        }
        if (data.no_acl_fs) {
            SYNO.SDS.iCloudSync.showNotWritable(path, data);
            return cb(false);
        }
        var giveUp = function (last) {
            SYNO.SDS.iCloudSync.showNotWritable(path, last || data);
            cb(false);
        };
        // First choice: access to just this folder. Only administrators,
        // and never for the home folders of all users, fall back to the
        // whole shared folder.
        var shareFallback = function () {
            if (!data.share || data.share === "homes" || !appWin.isAdmin) return giveUp();
            SYNO.SDS.iCloudSync.grantShare(data.share, function () {
                check(function (again) { return again && again.writable ? cb(true) : giveUp(again); });
            });
        };
        if (!data.real_path || !data.fs_path) return shareFallback();
        SYNO.SDS.iCloudSync.grantFolder(data, function () {
            check(function (again) { return again && again.writable ? cb(true) : shareFallback(); });
        });
    });
};

// DSM's Content-Security-Policy blocks inline onclick attributes. HTML
// rendered through body.update() marks clickable elements with
// class="ics-act" data-ics="<action>" instead, and this routes their clicks.
SYNO.SDS.iCloudSync._bindActions = function (panel, handler) {
    panel.on("afterrender", function () {
        panel.body.on("click", function (e) {
            var t = e.getTarget(".ics-act");
            if (!t || /ics-btn-disabled/.test(t.className)) return;
            e.preventDefault();
            handler(t.getAttribute("data-ics"));
        });
    }, panel, { single: true });
};

// DSM does not authenticate /webman/3rdparty/ CGIs on its own; api.cgi checks
// the session via authenticate.cgi, which needs the SynoToken when CSRF
// protection is enabled (#77). Ajax requests carry it as X-SYNO-TOKEN header,
// URLs that can't send headers (<img>, downloads) as SynoToken parameter.
SYNO.SDS.iCloudSync.API_URL = "/webman/3rdparty/iCloudSync/api.cgi";

// DSM stores the token URI-encoded and decodes it before use; do the same
SYNO.SDS.iCloudSync.synoToken = function () {
    var raw = "";
    try {
        if (typeof _S === "function") raw = _S("SynoToken") || "";
    } catch (e) {}
    if (!raw) {
        try { raw = (SYNO.SDS.Session && SYNO.SDS.Session.SynoToken) || ""; } catch (e2) {}
    }
    try { return decodeURIComponent(raw); } catch (e3) { return raw; }
};

SYNO.SDS.iCloudSync.apiUrl = function (query) {
    var token = SYNO.SDS.iCloudSync.synoToken();
    return SYNO.SDS.iCloudSync.API_URL + "?" + query +
        (token ? "&SynoToken=" + encodeURIComponent(token) : "");
};

Ext.Ajax.on("beforerequest", function (conn, options) {
    if (!options || typeof options.url !== "string" ||
        options.url.indexOf(SYNO.SDS.iCloudSync.API_URL) !== 0) return;
    var token = SYNO.SDS.iCloudSync.synoToken();
    if (token) options.headers = Ext.apply({}, options.headers, { "X-SYNO-TOKEN": token });
});

// Global click bridges for inline onclick attributes in dynamically rendered HTML.
// The OverviewTab repaints via body.update() which strips Ext event listeners,
// so we route clicks through these stable globals instead.
SYNO.SDS.iCloudSync.triggerReauth = function () {
    var appWin = SYNO.SDS.iCloudSync._activeAppWin;
    if (!appWin || !appWin.detailPanel) return;
    var data = appWin.detailPanel.overviewTab && appWin.detailPanel.overviewTab.currentAccountData;
    if (!data) return;
    var wizard = new SYNO.SDS.iCloudSync.AccountWizard({
        owner: appWin,
        appWin: appWin,
        accountList: appWin.accountList,
        reAuthAccountId: data.id,
        reAuthAppleId: data.apple_id
    });
    wizard.show();
};

SYNO.SDS.iCloudSync.triggerSyncNow = function () {
    var appWin = SYNO.SDS.iCloudSync._activeAppWin;
    if (!appWin || !appWin.detailPanel || !appWin.detailPanel.overviewTab) return;
    var ot = appWin.detailPanel.overviewTab;
    if (ot._startSync) ot._startSync();
};

// 3-choice dialog (move/redownload/cancel). `onChoice(choice)` receives
// "move", "clear", or "cancel".
SYNO.SDS.iCloudSync._showTargetMoveDialog = function (title, msg, onChoice) {
    SYNO.SDS.iCloudSync._showDialog({
        title: title,
        msg: msg,
        level: "question",
        width: 540, height: 360,
        buttons: [
            { text: SYNO.SDS.iCloudSync._T("dialog:btn_move"),       primary: true, choice: "move" },
            { text: SYNO.SDS.iCloudSync._T("dialog:btn_redownload"), choice: "clear" },
            { text: SYNO.SDS.iCloudSync._T("common:cancel"),         choice: "cancel" }
        ],
        onClick: function (choice) { onChoice(choice); }
    });
};

// --- App Instance ---
Ext.define("SYNO.SDS.iCloudSync.Instance", {
    extend: "SYNO.SDS.AppInstance",

    appWindowName: "SYNO.SDS.iCloudSync.MainWindow",

    constructor: function (config) {
        this.callParent([config]);
    },

    onStart: function () {
        if (this.window) {
            this.window.show();
            return;
        }
        this.window = this.openWindow(this.appWindowName, {
            appInstance: this
        });
    },

    onStop: function () {
        if (this.window) {
            this.window.close();
            this.window = null;
        }
    }
});

// --- Main Window (Border Layout) ---
Ext.define("SYNO.SDS.iCloudSync.MainWindow", {
    extend: "SYNO.SDS.AppWindow",

    constructor: function (config) {
        var self = this;

        // Inject styles for account list
        if (!document.getElementById("ics-styles")) {
            var style = document.createElement("style");
            style.id = "ics-styles";
            style.textContent =
                ".ics-account-item { display: flex; align-items: center; gap: 10px; padding: 10px 14px; margin: 4px 2px 4px 8px; cursor: pointer; border-radius: 8px; border: 1px solid transparent; }" +
                ".ics-account-item:first-child { margin-top: 8px; }" +
                ".ics-account-item:hover { background: #f4f8fc; border-color: #e0e5eb; }" +
                ".x-view-selected .ics-account-item, .ics-account-item.x-view-selected { background: #e3eefa !important; border-color: #c4d8f0 !important; }" +
                ".ics-acct-name { flex: 1; font-weight: 600; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #333; }" +
                // Navigation: services under an account, global pages below a line
                ".ics-nav-item { display: flex; align-items: center; gap: 10px; padding: 7px 14px; margin: 2px 2px 2px 8px; cursor: pointer; border-radius: 8px; border: 1px solid transparent; font-size: 13px; color: #333; }" +
                ".ics-nav-item:hover { background: #f4f8fc; border-color: #e0e5eb; }" +
                ".ics-nav-sub { margin-left: 30px; }" +
                // Menus with one choice of several: DSM's radio image in place of the checkbox
                ".ics-radio-menu .x-menu-group-item .x-menu-item-icon { background-image: url(/scripts/ext-3/ux/images/svg/radio_button.svg) !important; }" +
                // Drive file list: no grid lines, quiet header
                // Tick column: room for the 18 px checkbox, same row height as files
                ".ics-drive-files .x-grid3-col-ics-drive-fcheck { padding: 7px 4px 0 !important; height: 34px; box-sizing: border-box; }" +
                ".ics-drive-files .x-grid3, .ics-drive-files .x-grid3-body, .ics-drive-files .x-panel-body { border: none !important; }" +
                ".ics-drive-files .x-grid3-header { background: #fff !important; border: none !important; border-bottom: 1px solid #e8edf2 !important; }" +
                ".ics-drive-files .x-grid3-hd-row td, .ics-drive-files .x-grid3-hd { border: none !important; background: #fff !important; }" +
                ".ics-drive-files .x-grid3-hd-inner { color: #888; font-weight: normal; background: none !important; padding: 8px 10px; }" +
                ".ics-drive-files .x-grid3-row, .ics-drive-files .x-grid3-row td, .ics-drive-files .x-grid3-row-table { border: none !important; }" +
                ".ics-drive-files .x-grid3-row-alt { background: #fff; }" +
                ".ics-drive-files .x-grid3-cell-inner { padding: 7px 10px; line-height: 20px; }" +
                ".ics-drive-files .x-grid3-row-over { background: #f4f8fc !important; }" +
                ".ics-drive-files .x-grid3-row-selected, .ics-drive-files .x-grid3-row-selected td { background: #e3eefa !important; }" +
                // Same inset line as between accounts and global pages before, now above the pinned block
                ".ics-nav-bottom { position: relative; }" +
                ".ics-nav-bottom::before { content: \"\"; position: absolute; top: 0; left: 14px; right: 14px; height: 1px; background: #e0e5eb; }" +
                ".x-view-selected.ics-nav-item { background: #e3eefa !important; border-color: #c4d8f0 !important; }" +
                ".ics-nav-ico { width: 18px; height: 18px; flex-shrink: 0; background-size: 18px; background-repeat: no-repeat; background-position: center; }" +
                ".ics-nav-ico-photos { background-image: url(\"/webman/3rdparty/iCloudSync/images/photos.svg\"); }" +
                ".ics-nav-ico-drive { background-image: url(\"/webman/3rdparty/iCloudSync/images/icloud.svg\"); }" +
                ".ics-nav-ico-apps { background-image: url(\"/webman/3rdparty/iCloudSync/images/appstore.svg\"); }" +
                ".ics-nav-ico-notify { background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%238a949e'%3E%3Cpath d='M12 22c1.1 0 2-.9 2-2h-4c0 1.1.9 2 2 2zm6-6v-5c0-3.07-1.64-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 1.5v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2z'/%3E%3C/svg%3E\"); }" +
                ".ics-nav-ico-log { background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%238a949e'%3E%3Cpath d='M14 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm-3-5V3.5L18.5 9H13z'/%3E%3C/svg%3E\"); }" +
                ".ics-nav-ico-about { background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%238a949e'%3E%3Cpath d='M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z'/%3E%3C/svg%3E\"); }" +
                // iCloud icon in account list
                ".ics-acct-icon { width: 32px; height: 32px; flex-shrink: 0; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%23057feb'%3E%3Cpath d='M19.35 10.04C18.67 6.59 15.64 4 12 4 9.11 4 6.6 5.64 5.35 8.04 2.34 8.36 0 10.91 0 14c0 3.31 2.69 6 6 6h13c2.76 0 5-2.24 5-5 0-2.64-2.05-4.78-4.65-4.96z'/%3E%3C/svg%3E\"); background-size: 28px; background-repeat: no-repeat; background-position: center; }" +
                // Status badges (green dot = ok, red = error, orange = warning)
                ".ics-acct-badge { width: 18px; height: 18px; border-radius: 50%; flex-shrink: 0; }" +
                // Service badges: the account's, smaller; syncing turns like the status icon
                ".ics-svc-label { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }" +
                ".ics-nav-item .ics-acct-badge { width: 14px; height: 14px; background-size: 11px !important; }" +
                ".ics-acct-badge-syncing { background: #057feb; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='white'%3E%3Cpath d='M12 4V1L8 5l4 4V6c3.31 0 6 2.69 6 6 0 1.01-.25 1.97-.7 2.8l1.46 1.46C19.54 15.03 20 13.57 20 12c0-4.42-3.58-8-8-8zm0 14c-3.31 0-6-2.69-6-6 0-1.01.25-1.97.7-2.8L5.24 7.74C4.46 8.97 4 10.43 4 12c0 4.42 3.58 8 8 8v3l4-4-4-4v3z'/%3E%3C/svg%3E\"); background-size: 11px; background-repeat: no-repeat; background-position: center; animation: ics-spin 1.5s linear infinite; }" +
                ".ics-acct-badge-ok { background: #4caf50; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 18 18' fill='white'%3E%3Cpath d='M7 12.17L3.83 9l-1.06 1.06L7 14.24l8.24-8.24-1.06-1.06L7 12.17z'/%3E%3C/svg%3E\"); background-size: 14px; background-repeat: no-repeat; background-position: center; }" +
                ".ics-acct-badge-err { background: #e04040; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 18 18' fill='white'%3E%3Cpath d='M9 3.5a1 1 0 011 1v5a1 1 0 01-2 0v-5a1 1 0 011-1zm0 9a1 1 0 110 2 1 1 0 010-2z'/%3E%3C/svg%3E\"); background-size: 14px; background-repeat: no-repeat; background-position: center; }" +
                ".ics-acct-badge-warn { background: #f0a030; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 18 18' fill='white'%3E%3Cpath d='M9 3.5a1 1 0 011 1v5a1 1 0 01-2 0v-5a1 1 0 011-1zm0 9a1 1 0 110 2 1 1 0 010-2z'/%3E%3C/svg%3E\"); background-size: 14px; background-repeat: no-repeat; background-position: center; }" +
                // Toolbar buttons (Cloud Sync style)
                ".ics-tb-btn { display: flex; align-items: center; justify-content: center; border-radius: 4px; font-size: 18px; font-weight: 600; cursor: pointer; user-select: none; border: 1px solid #ccc; background: #f5f5f5; color: #333; }" +
                ".ics-tb-btn:hover { background: #eaeaea; }" +
                ".ics-tb-btn:active { background: #ddd; }" +
                ".ics-tb-btn-blue { background: #057feb; color: #fff; border-color: #057feb; }" +
                ".ics-tb-btn-blue:hover { background: #046fd0; }" +
                ".ics-tb-btn-blue:active { background: #0360b5; }" +
                ".ics-tb-btn-disabled { opacity: 0.4; cursor: default !important; }" +
                ".ics-tb-btn-disabled:hover { background: #f5f5f5; }" +
                ".ics-album-grid .x-grid3-row { border-bottom: 1px solid #f0f0f0; cursor: pointer; border-left: none; border-right: none; border-top: none; }" +
                ".ics-album-grid .x-grid3 { border: none; }" +
                ".ics-album-grid .x-grid3-body { border: none; }" +
                ".ics-album-grid .x-panel-body { border: none; }" +
                ".ics-album-grid .x-grid3-row-over { background: #f0f5fa; }" +
                ".ics-album-grid .x-grid3-row-selected td { background: #e8f0fe !important; }" +
                ".ics-album-grid .x-grid3-row-selected span { color: #333 !important; }" +
                ".ics-album-grid .x-grid3-cell-inner { padding: 6px 8px; line-height: 22px; }" +
                ".ics-album-grid .x-grid3-col-ics-sync-check { padding: 6px 0 0 0; text-align: center; }" +
                ".ics-album-grid .ics-library-header { cursor: pointer; }" +
                ".ics-album-grid .ics-library-header td { padding: 8px 8px 6px !important; }" +
                ".ics-album-grid .ics-library-header:hover { background: #f5f7fa; }" +
                // Chevron: points down when expanded, right (›) when collapsed
                ".ics-library-arrow { display: inline-block; position: relative; width: 12px; height: 12px; vertical-align: middle; margin: -2px 4px 0 0; transition: transform 0.15s; }" +
                ".ics-library-arrow::before { content: ''; position: absolute; left: 3px; top: 1px; width: 5px; height: 5px; border-right: 1.5px solid #8a949e; border-bottom: 1.5px solid #8a949e; transform: rotate(45deg); }" +
                ".ics-library-arrow.collapsed { transform: rotate(-90deg); }" +
                // Native-style checkboxes
                ".syno-ux-checkbox, .syno-ux-checkbox-checked, .syno-ux-checkbox-indeterminate { display: inline-block; border: 1px solid #b0b8c0; border-radius: 3px; background: #fff; cursor: pointer; }" +
                ".syno-ux-checkbox-checked { background: #057feb; border-color: #057feb; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='white'%3E%3Cpath d='M6.5 11.5L3 8l1-1 2.5 2.5L12 4l1 1z'/%3E%3C/svg%3E\"); background-size: 16px; background-repeat: no-repeat; background-position: center; }" +
                ".syno-ux-checkbox-indeterminate { background: #057feb; border-color: #057feb; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='white'%3E%3Crect x='3' y='7' width='10' height='2' rx='1'/%3E%3C/svg%3E\"); background-size: 16px; background-repeat: no-repeat; background-position: center; }" +
                // Settings form layout

                // Section titles in settings
                ".ics-section-title { font-size: 14px; font-weight: 600; color: #333; padding-bottom: 8px; margin-bottom: 8px; border-bottom: 1px solid #e8edf2; }" +
                // DSM-style cards
                ".ics-card { background: #fff; border: 1px solid #e8edf2; border-radius: 8px; padding: 20px; margin-bottom: 16px; }" +
                ".ics-card-title { font-size: 15px; font-weight: bold; color: #333; margin-bottom: 16px; padding-bottom: 10px; border-bottom: 1px solid #e8edf2; }" +
                ".ics-info-table { width: 100%; border-collapse: collapse; }" +
                ".ics-info-table td { padding: 7px 0; font-size: 13px; }" +
                ".ics-info-table td:first-child { color: #888; width: 160px; }" +
                ".ics-info-table td:last-child { color: #333; }" +
                // Status badge
                ".ics-status-ok { color: #4caf50; }" +
                ".ics-status-warn { color: #f0a030; }" +
                ".ics-status-err { color: #e04040; }" +
                // Tab bar spacing
                ".ics-detail-tabs > .x-tab-panel-header { padding: 0 12px 0 12px; height: 45px; border-bottom: 1px solid #e0e5eb; }" +
                ".ics-detail-tabs .x-tab-strip-wrap { padding-top: 8px; }" +
                ".ics-detail-tabs .x-tab-strip li { margin-right: 8px; }" +
                ".ics-detail-tabs .x-tab-strip a { padding: 8px 16px; }" +
                // Overview status card (Cloud Sync style)
                ".ics-status-icon { width: 52px; height: 52px; border-radius: 50%; flex-shrink: 0; }" +
                ".ics-icon-ok { background: #4caf50; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='white'%3E%3Cpath d='M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41L9 16.17z'/%3E%3C/svg%3E\"); background-size: 28px; background-repeat: no-repeat; background-position: center; }" +
                ".ics-icon-syncing { background: #057feb; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='white'%3E%3Cpath d='M12 4V1L8 5l4 4V6c3.31 0 6 2.69 6 6 0 1.01-.25 1.97-.7 2.8l1.46 1.46C19.54 15.03 20 13.57 20 12c0-4.42-3.58-8-8-8zm0 14c-3.31 0-6-2.69-6-6 0-1.01.25-1.97.7-2.8L5.24 7.74C4.46 8.97 4 10.43 4 12c0 4.42 3.58 8 8 8v3l4-4-4-4v3z'/%3E%3C/svg%3E\"); background-size: 28px; background-repeat: no-repeat; background-position: center; animation: ics-spin 1.5s linear infinite; }" +
                ".ics-icon-err { background: #e04040; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='white'%3E%3Cpath d='M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z'/%3E%3C/svg%3E\"); background-size: 28px; background-repeat: no-repeat; background-position: center; }" +
                ".ics-icon-warn { background: #f0a030; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='white'%3E%3Cpath d='M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z'/%3E%3C/svg%3E\"); background-size: 28px; background-repeat: no-repeat; background-position: center; }" +
                ".ics-icon-idle { background: #b0bec5; background-image: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='white'%3E%3Cpath d='M19.35 10.04C18.67 6.59 15.64 4 12 4 9.11 4 6.6 5.64 5.35 8.04 2.34 8.36 0 10.91 0 14c0 3.31 2.69 6 6 6h13c2.76 0 5-2.24 5-5 0-2.64-2.05-4.78-4.65-4.96z'/%3E%3C/svg%3E\"); background-size: 28px; background-repeat: no-repeat; background-position: center; }" +
                "@keyframes ics-spin { from { transform: rotate(0deg); } to { transform: rotate(-360deg); } }" +
                // Small spinner, e.g. while a Drive folder is fetched
                ".ics-spinner { display: inline-block; width: 13px; height: 13px; margin: 0 8px -2px 0; border: 2px solid #d5dde6; border-top-color: #057feb; border-radius: 50%; animation: ics-spinner 0.8s linear infinite; }" +
                "@keyframes ics-spinner { to { transform: rotate(360deg); } }" +
                ".ics-status-title { font-size: 18px; font-weight: 600; color: #333; line-height: 1.3; }" +
                ".ics-status-subtitle { font-size: 13px; color: #666; margin-top: 4px; line-height: 1.4; }" +
                // Overview action buttons
                ".ics-ov-action-btn { display: inline-block; padding: 6px 16px; border-radius: 4px; text-decoration: none; font-size: 13px; cursor: pointer; border: 1px solid #ccc; color: #333; background: #fafafa; }" +
                ".ics-ov-action-btn:hover { background: #f0f0f0; }" +
                ".ics-btn-blue { background: #057feb; color: #fff !important; border-color: #057feb; }" +
                ".ics-btn-blue:hover { background: #046fd0; }" +
                ".ics-btn-red { background: #e04040; color: #fff !important; border-color: #e04040; }" +
                ".ics-btn-red:hover { background: #c93636; }" +
                ".ics-btn-disabled { opacity: 0.5; pointer-events: none; cursor: default; }" +
                // Cart button: render icon to the left of text with proper spacing
                ".ics-cart-btn button { background-image: none !important; padding-left: 24px !important; background-repeat: no-repeat !important; background-position: 4px center !important; background-size: 16px 16px !important; }" +
                ".ics-cart-btn button { background-image: url('/webman/3rdparty/iCloudSync/images/gallery_16.png') !important; }";
            document.head.appendChild(style);
        }

        SYNO.SDS.iCloudSync._activeAppWin = this;

        this.accountList = new SYNO.SDS.iCloudSync.AccountList({
            appWin: this
        });

        this.detailPanel = new SYNO.SDS.iCloudSync.DetailPanel({
            appWin: this
        });

        this.statusBar = new SYNO.SDS.iCloudSync.StatusBar({
            appWin: this
        });

        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("app:title"),
            width: 900,
            height: 560,
            minWidth: 750,
            minHeight: 450,
            resizable: true,
            maximizable: true,
            minimizable: true,
            layout: "border",
            items: [
                this.accountList,
                this.detailPanel,
                this.statusBar
            ]
        }, config);

        this.callParent([cfg]);
        this.loadStatus();
        this.accountList.refreshAccounts();
    },

    // Helper: call our Python CGI backend via the 3rdparty path
    // Always POST: parameters (Apple ID password, 2FA code) must not end up
    // in proxy access logs or browser history, and api.cgi refuses GET for
    // anything that changes state (#90).
    apiRequest: function (method, params, callback, timeoutMs) {
        var url = "/webman/3rdparty/iCloudSync/api.cgi";
        var allParams = Ext.apply({ method: method }, params || {});
        Ext.Ajax.request({
            url: url,
            params: allParams,
            method: "POST",
            // ExtJS defaults to 30s. Apple sign-in and album listing for
            // large libraries routinely take longer, and the request then
            // failed with a bare "connection failed" (#68, #81).
            timeout: timeoutMs || 120000,
            success: function (response) {
                try {
                    var json = Ext.decode(response.responseText);
                    var errMsg = json.error ? SYNO.SDS.iCloudSync.errText(json.error.key, json.error.args, json.error.message) : "";
                    if (callback) callback(json.success, json.data || {}, errMsg, json.error || null);
                } catch (e) {
                    if (callback) callback(false, {}, SYNO.SDS.iCloudSync._T("common:invalid_response"));
                }
            },
            failure: function (response) {
                var detail = "";
                if (response && response.isTimeout) {
                    detail = " (timeout)";
                } else if (response && response.status > 0) {
                    detail = " (HTTP " + response.status + ")";
                }
                if (callback) callback(false, {}, SYNO.SDS.iCloudSync._T("common:connection_failed") + detail);
            }
        });
    },

    loadStatus: function () {
        var self = this;
        this.apiRequest("status", { action: "get" }, function (success, data) {
            if (success && data) {
                self.statusBar.updateStatus(data);
            }
        });
    }
});

// --- Navigation (West Panel): accounts, their services, global pages ---
Ext.define("SYNO.SDS.iCloudSync.AccountList", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        this.accounts = [];
        this.current = null;  // {kind, accountId}

        var fields = ["key", "kind", "account_id", "label", "status", "svc"];
        this._svc = {};  // account id -> {photos: {state, pct}, drive: …} (status poll)
        this.navStore = new Ext.data.JsonStore({ fields: fields, data: [] });
        // Global pages, pinned to the bottom edge of the window
        this.globalStore = new Ext.data.JsonStore({ fields: fields, data: [
            { key: "notify", kind: "notify", label: T("nav:notifications") },
            { key: "log", kind: "log", label: T("tab:log") },
            { key: "about", kind: "about", label: T("tab:about") }
        ]});

        var makeView = function (store, scroll) {
            return new Ext.DataView({
            store: store,
            tpl: new Ext.XTemplate(
                '<tpl for=".">',
                '<tpl if="kind == \'account\'">',
                '<div class="ics-nav-row ics-account-item x-view-item">',
                '<div class="ics-acct-icon"></div>',
                '<div class="ics-acct-name">{label:htmlEncode}</div>',
                '<tpl if="status == \'authenticated\'"><div class="ics-acct-badge ics-acct-badge-ok"></div></tpl>',
                '<tpl if="status == \'re_auth_needed\'"><div class="ics-acct-badge ics-acct-badge-err"></div></tpl>',
                '<tpl if="status == \'pending_2fa\'"><div class="ics-acct-badge ics-acct-badge-warn"></div></tpl>',
                '</div></tpl>',
                '<tpl if="kind == \'photos\' || kind == \'drive\'">',
                '<div class="ics-nav-row ics-nav-item ics-nav-sub x-view-item"><span class="ics-nav-ico ics-nav-ico-{kind}"></span>',
                '<span class="ics-svc-label">{label:htmlEncode}</span>',
                '<tpl if="svc == \'syncing\' || svc == \'ok\' || svc == \'warn\'"><div class="ics-acct-badge ics-acct-badge-{svc}"></div></tpl>',
                '<tpl if="svc == \'error\'"><div class="ics-acct-badge ics-acct-badge-err"></div></tpl>',
                '</div>',
                '</tpl>',
                '<tpl if="kind == \'empty\'"><div class="ics-nav-row" style="padding: 20px; text-align: center; color: #999;">{label}</div></tpl>',
                '<tpl if="kind == \'notify\' || kind == \'log\' || kind == \'about\'">',
                '<div class="ics-nav-row ics-nav-item x-view-item"><span class="ics-nav-ico ics-nav-ico-{kind}"></span>{label:htmlEncode}</div>',
                '</tpl>',
                '</tpl>'
            ),
            itemSelector: "div.ics-nav-row",
            singleSelect: true,
            autoScroll: scroll,
            listeners: {
                click: function (view, idx) {
                    var r = store.getAt(idx);
                    if (!r || r.get("kind") === "empty") {
                        self._markSelected();
                        return;
                    }
                    self.select(r.get("kind"), r.get("account_id"));
                }
            }
            });
        };
        this.dataView = makeView(this.navStore, true);
        this.globalView = makeView(this.globalStore, false);

        // Cloud Sync style toolbar: wide blue "+" and smaller settings-style "−"
        this.addBtn = new SYNO.ux.Button({
            itemId: "createConnection", text: "+", flex: 2, height: 28,
            cls: "syno-ux-button-blue",
            handler: function () { self.onAddAccount(); }
        });
        this.removeBtn = new SYNO.ux.Button({
            itemId: "removeConnection", text: "−", flex: 1, height: 28, disabled: true,
            handler: function () { self.onRemoveAccount(); }
        });
        this.toolbarPanel = new Ext.Panel({
            region: "north", height: 46, border: false,
            layout: { type: "hbox" },
            bodyStyle: "padding: 8px 8px; background: #fff; border-bottom: 1px solid #e0e5eb;",
            items: [this.addBtn, { xtype: "spacer", width: 6 }, this.removeBtn]
        });

        var cfg = Ext.apply({
            region: "west", width: 250, split: true, collapsible: false,
            layout: "border", border: false, cls: "ics-west-panel",
            items: [
                this.toolbarPanel,
                { region: "center", layout: "fit", border: false, items: [this.dataView] },
                { region: "south", height: 126, layout: "fit", border: false,
                  bodyCssClass: "ics-nav-bottom", bodyStyle: "padding-top: 8px;", items: [this.globalView] }
            ]
        }, config);
        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
        this.on("destroy", function () { if (self._pollTimer) clearTimeout(self._pollTimer); });
    },

    _account: function (id) {
        for (var i = 0; i < this.accounts.length; i++) {
            if (this.accounts[i].id === id) return this.accounts[i];
        }
        return null;
    },

    _rows: function () {
        var T = SYNO.SDS.iCloudSync._T, rows = [];
        if (!this.accounts.length) {
            rows.push({ key: "empty", kind: "empty", label: T("account:empty_list") });
        }
        var svc = this._svc;
        this.accounts.forEach(function (a) {
            var sv = a.services || { photos: true, drive: false }, live = svc[a.id] || {};
            var state = function (k) { return (live[k] || {}).state || ""; };
            rows.push({ key: "account:" + a.id, kind: "account", account_id: a.id, label: a.apple_id, status: a.status });
            if (sv.photos) rows.push({ key: "photos:" + a.id, kind: "photos", account_id: a.id, label: T("nav:photos"), svc: state("photos") });
            if (sv.drive) rows.push({ key: "drive:" + a.id, kind: "drive", account_id: a.id, label: T("nav:drive"), svc: state("drive") });
        });
        return rows;
    },

    // Service states for the badges and the account page: every few
    // seconds while something syncs, otherwise every 15 s
    pollServices: function () {
        var self = this;
        if (this._pollTimer) clearTimeout(this._pollTimer);
        this.appWin.apiRequest("status", { action: "get" }, function (success, data) {
            var busy = false;
            if (success && data && data.services) {
                var before = Ext.encode(self._svc);
                self._svc = data.services;
                Ext.iterate(self._svc, function (id, v) {
                    Ext.iterate(v, function (k, s) { if (s.state === "syncing") busy = true; });
                });
                if (Ext.encode(self._svc) !== before) {
                    self.navStore.loadData(self._rows());
                    self._markSelected();
                    var tab = self.appWin.detailPanel && self.appWin.detailPanel.accountTab;
                    if (tab && tab.isVisible() && tab.accountData) tab.refresh();
                }
            }
            if (self.isDestroyed) return;
            self._pollTimer = setTimeout(function () { self.pollServices(); }, busy ? 3000 : 15000);
        });
    },

    // Highlight the current entry in whichever of the two lists holds it
    _markSelected: function () {
        if (!this.current) return;
        var c = this.current;
        var key = (c.kind === "account" || c.kind === "photos" || c.kind === "drive") ? c.kind + ":" + c.accountId : c.kind;
        [[this.navStore, this.dataView], [this.globalStore, this.globalView]].forEach(function (pair) {
            var idx = pair[0].findExact("key", key);
            if (idx >= 0) pair[1].select(idx);
            else pair[1].clearSelections();
        });
    },

    // kind: account | photos | drive (with accountId) or notify | log | about
    select: function (kind, accountId) {
        var dp = this.appWin.detailPanel;
        var prev = this.current && this.current.accountId;
        if (accountId) {
            var acc = this._account(accountId);
            if (!acc) return;
            if (accountId !== prev || this._reload) dp.loadAccount(acc);
            this._reload = false;
        } else if (!this.accounts.length) {
            dp.clearAccount();
        }
        // Global pages keep the account in mind for when the user comes back
        this.current = { kind: kind, accountId: accountId || (this.current && this.current.accountId) || null };
        this._markSelected();
        this.enableRemoveBtn(!!accountId);
        dp.showView(kind);
    },

    enableRemoveBtn: function (enabled) {
        this.removeBtn.setDisabled(!enabled);
    },

    onAddAccount: function () {
        var wizard = new SYNO.SDS.iCloudSync.AccountWizard({ appWin: this.appWin, accountList: this });
        wizard.show();
    },

    onRemoveAccount: function () {
        var self = this, acc = this.current && this._account(this.current.accountId);
        if (!acc) return;
        this.appWin.getMsgBox().confirmDelete(
            SYNO.SDS.iCloudSync._T("account:remove_title"),
            SYNO.SDS.iCloudSync._T("account:remove_confirm", [Ext.util.Format.htmlEncode(acc.apple_id)]),
            function (btn) {
                if (btn !== "yes") return;
                self.appWin.apiRequest("account", { action: "remove", account_id: acc.id }, function () {
                    self.current = null;
                    self.enableRemoveBtn(false);
                    self.appWin.detailPanel.clearAccount();
                    self.refreshAccounts();
                    self.appWin.loadStatus();
                });
            }
        );
    },

    // Reload the list (account status, services) and keep or move the
    // selection: selectAccountId picks that account, staying on the same
    // kind of page if the account has it.
    refreshAccounts: function (selectAccountId) {
        var self = this;
        this.appWin.apiRequest("account", { action: "list" }, function (success, data) {
            if (!success || !data || !data.accounts) return;
            self.accounts = data.accounts;
            // Package-wide settings (log level/retention, clearing logs) are for admins
            self.appWin.isAdmin = !!data.is_admin;
            Ext.ComponentMgr.all.each(function (c) { if (c.applyAdmin) c.applyAdmin(self.appWin.isAdmin); });
            self.navStore.loadData(self._rows());
            if (!self._polling) {
                self._polling = true;
                self.pollServices();
            }
            var cur = self.current || {};
            var isAccountView = cur.kind === "account" || cur.kind === "photos" || cur.kind === "drive";
            var acc = self._account(selectAccountId || cur.accountId) || self.accounts[0] || null;
            if (acc && (selectAccountId || isAccountView || !cur.kind)) {
                var kind = isAccountView ? cur.kind : "account";
                var sv = acc.services || {};
                if ((kind === "photos" && !sv.photos) || (kind === "drive" && !sv.drive)) kind = "account";
                self._reload = true;
                self.select(kind, acc.id);
            } else {
                if (acc && acc.id !== cur.accountId) self.appWin.detailPanel.loadAccount(acc);
                self.current = { kind: cur.kind || "account", accountId: acc ? acc.id : null };
                self.select(self.current.kind, null);
            }
        });
    }
});

// --- Detail Panel (Center, TabPanel) ---
// Shows the tabs of what is selected in the navigation on the left: the
// account page, the photo or Drive service of an account, or a global page.
Ext.define("SYNO.SDS.iCloudSync.DetailPanel", {
    extend: "SYNO.ux.TabPanel",

    constructor: function (config) {
        var T = SYNO.SDS.iCloudSync._T, w = { appWin: config.appWin };
        this.accountTab = new SYNO.SDS.iCloudSync.AccountTab(w);
        this.overviewTab = new SYNO.SDS.iCloudSync.OverviewTab(w);
        this.overviewTab.title = T("tab:status");
        this.albumTab = new SYNO.SDS.iCloudSync.AlbumGrid(w);
        this.folderTab = new SYNO.SDS.iCloudSync.SyncSettings({ appWin: config.appWin, part: "folder" });
        this.settingsTab = new SYNO.SDS.iCloudSync.GeneralSettings(w);
        this.immichTab = new SYNO.SDS.iCloudSync.ImmichSettings(w);
        this.freeTab = new SYNO.SDS.iCloudSync.FreeIcloudSettings(w);
        this.driveStatusTab = new SYNO.SDS.iCloudSync.DriveStatus(w);
        this.driveFoldersTab = new SYNO.SDS.iCloudSync.DriveFolders(w);
        this.driveTargetTab = new SYNO.SDS.iCloudSync.DriveSettings({ appWin: config.appWin, part: "target" });
        this.driveSettingsTab = new SYNO.SDS.iCloudSync.DriveSettings({ appWin: config.appWin, part: "general" });
        this.notifyTab = new SYNO.SDS.iCloudSync.NotificationSettings(w);
        this.logTab = new SYNO.SDS.iCloudSync.LogViewer(w);
        this.aboutTab = new SYNO.SDS.iCloudSync.AboutTab(w);

        this.views = {
            account: [this.accountTab],
            photos: [this.overviewTab, this.albumTab, this.folderTab, this.immichTab, this.freeTab, this.settingsTab],
            drive: [this.driveStatusTab, this.driveFoldersTab, this.driveTargetTab, this.driveSettingsTab],
            notify: [this.notifyTab],
            log: [this.logTab],
            about: [this.aboutTab]
        };
        this.driveTabs = this.views.drive;
        this._lastTab = {};
        this.currentView = null;

        var self = this;
        var items = [];
        Ext.iterate(this.views, function (k, tabs) { items = items.concat(tabs); });

        var cfg = Ext.apply({
            region: "center",
            activeTab: 0,
            plain: true,
            cls: "ics-detail-tabs",
            // Tabs are filled by loadAccount whether visible or not (the
            // overview writes into its body), so all of them must exist
            deferredRender: false,
            layoutOnTabChange: true,
            items: items,
            listeners: {
                tabchange: function (panel, tab) {
                    if (self.currentView) self._lastTab[self.currentView] = tab;
                    if (tab === self.albumTab && self.currentAccount &&
                        self.currentAccount.status === "authenticated" &&
                        !self.albumTab.currentAccountId) {
                        self.albumTab.loadAlbums(self.currentAccount.id);
                    }
                }
            }
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    showView: function (kind) {
        var self = this, visible = this.views[kind] || this.views.account;
        if (!this.rendered) {
            this.on("afterrender", function () { self.showView(kind); }, this, { single: true });
            return;
        }
        this.currentView = kind;
        this.items.each(function (tab) {
            if (visible.indexOf(tab) >= 0) self.unhideTabStripItem(tab);
            else self.hideTabStripItem(tab);
        });
        var last = this._lastTab[kind];
        var target = last && visible.indexOf(last) >= 0 ? last : visible[0];
        if (this.getActiveTab() === target) {
            target.fireEvent("activate", target);
        } else {
            this.setActiveTab(target);
        }
        this._lastTab[kind] = target;
    },

    clearAccount: function () {
        this.currentAccount = null;
        this.accountTab.clearAccount();
        if (this.overviewTab.clearAccount) this.overviewTab.clearAccount();
        this.albumTab.currentAccountId = null;
        this.immichTab.accountId = null;
        this.freeTab.accountId = null;
        this.folderTab.currentAccountId = null;
        this.settingsTab.clearAccount();
        this.driveTabs.forEach(function (t) { t.clearAccount(); });
    },

    loadAccount: function (accountData) {
        if (!accountData) {
            this.clearAccount();
            return;
        }
        this.currentAccount = accountData;
        this.accountTab.loadAccount(accountData);
        this.overviewTab.loadAccount(accountData);
        this.folderTab.loadConfig(accountData.id);
        this.settingsTab.loadAccount(accountData.id);
        this.immichTab.loadAccount(accountData.id);
        this.freeTab.loadAccount(accountData.id);
        this.driveTabs.forEach(function (t) { t.loadAccount(accountData); });
        if (accountData.status === "authenticated") {
            if (this.getActiveTab() === this.albumTab) {
                this.albumTab.loadAlbums(accountData.id);
            } else {
                // Reset so the tabchange listener loads them
                this.albumTab.currentAccountId = null;
            }
        }
    }
});

// --- Overview Tab ---
Ext.define("SYNO.SDS.iCloudSync.OverviewTab", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("tab:overview"),
            layout: "fit",
            border: false,
            autoScroll: true,
            bodyStyle: "background: #f5f8fb;",
            html: '<div style="text-align: center; padding: 60px 20px; color: #999;">' +
                  '<div style="font-size: 48px; margin-bottom: 16px;">\u2601</div>' +
                  '<h2 style="color: #555; margin-bottom: 8px;">' + SYNO.SDS.iCloudSync._T("app:title") + '</h2>' +
                  '<p>' + SYNO.SDS.iCloudSync._T("overview:empty_subtitle") + '</p>' +
                  '</div>'
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    clearAccount: function () {
        this.currentAccountData = null;
        var emptyHtml = '<div style="text-align: center; padding: 60px 20px; color: #999;">' +
                  '<div style="font-size: 48px; margin-bottom: 16px;">\u2601</div>' +
                  '<h2 style="color: #555; margin-bottom: 8px;">' + SYNO.SDS.iCloudSync._T("app:title") + '</h2>' +
                  '<p>' + SYNO.SDS.iCloudSync._T("overview:empty_subtitle") + '</p>' +
                  '</div>';
        if (this.body) this.body.update(emptyHtml);
    },

    _statusHtml: function (iconCls, title, subtitle, btnId, btnLabel, btnCls) {
        // Cloud Sync style: status card with large icon, title, subtitle, and action button
        var btnHtml = "";
        if (btnId && btnLabel) {
            var inline = "";
            if (btnId === "ics-reauth-btn") {
                inline = ' onclick="SYNO.SDS.iCloudSync.triggerReauth();return false;"';
            } else if (btnId === "ics-sync-now-btn") {
                inline = ' onclick="SYNO.SDS.iCloudSync.triggerSyncNow();return false;"';
            }
            btnHtml = '<div class="ics-ov-btn-row" style="margin-top: 12px;">' +
                '<a href="#" id="' + btnId + '" class="ics-ov-action-btn ' + (btnCls || "") + '"' + inline + '>' + btnLabel + '</a>' +
                '</div>';
        }
        return '<div class="ics-card" style="padding: 28px 32px;">' +
            '<div style="display: flex; align-items: center; gap: 20px;">' +
            '<div class="ics-status-icon ' + iconCls + '"></div>' +
            '<div style="flex: 1;">' +
            '<div class="ics-status-title">' + title + '</div>' +
            '<div class="ics-status-subtitle" id="ics-ov-subtitle">' + subtitle + '</div>' +
            btnHtml +
            '</div>' +
            '</div>' +
            '</div>';
    },

    _formatSize: function (size) {
        if (!size || size <= 0) return "—";
        if (size < 1024 * 1024) return Math.round(size / 1024) + " KB";
        if (size < 1024 * 1024 * 1024) return (size / (1024 * 1024)).toFixed(1) + " MB";
        return (size / (1024 * 1024 * 1024)).toFixed(2) + " GB";
    },

    _formatDate: function (ts) {
        return SYNO.SDS.iCloudSync.fmtDate(ts);
    },

    loadAccount: function (accountData) {
        var self = this;
        if (this._syncPollTimer) {
            clearTimeout(this._syncPollTimer);
            this._syncPollTimer = null;
        }
        this.currentAccountData = accountData;
        // Error of a sync that just failed, kept across this re-render
        var pendingSyncError = this._pendingSyncError;
        this._pendingSyncError = null;

        var statusCard;
        if (accountData.status === "authenticated") {
            statusCard = this._statusHtml(
                "ics-icon-ok",
                SYNO.SDS.iCloudSync._T("overview:status_uptodate"),
                SYNO.SDS.iCloudSync._T("overview:status_connected"),
                "ics-sync-now-btn", SYNO.SDS.iCloudSync._T("overview:btn_sync_now"), "ics-btn-blue"
            );
        } else if (accountData.status === "pending_2fa") {
            statusCard = this._statusHtml(
                "ics-icon-warn",
                SYNO.SDS.iCloudSync._T("overview:status_pending_2fa"),
                SYNO.SDS.iCloudSync._T("overview:status_2fa_pending_msg"),
                "ics-reauth-btn", SYNO.SDS.iCloudSync._T("overview:btn_reauth"), "ics-btn-blue"
            );
        } else if (accountData.status === "re_auth_needed") {
            statusCard = this._statusHtml(
                "ics-icon-err",
                SYNO.SDS.iCloudSync._T("overview:status_reauth_needed"),
                SYNO.SDS.iCloudSync._T("overview:status_session_expired"),
                "ics-reauth-btn", SYNO.SDS.iCloudSync._T("overview:btn_reauth"), "ics-btn-red"
            );
        } else {
            statusCard = this._statusHtml(
                "ics-icon-idle",
                SYNO.SDS.iCloudSync._T("app:title"),
                accountData.status || "--",
                null, null
            );
        }

        var cs = this._cachedStats || {};
        var html = '<div style="padding: 20px;">' +
            statusCard +
            // Connection info card
            '<div class="ics-card">' +
            // Account data (Apple ID, sign-in) is on the account page
            '<div class="ics-card-title">' + SYNO.SDS.iCloudSync._T("common:details") + '</div>' +
            '<table class="ics-info-table">' +
            '<tr><td>' + SYNO.SDS.iCloudSync._T("overview:label_synced") + '</td><td id="ics-ov-synced">' + (cs.syncedText || '\u2014') + '</td></tr>' +
            '<tr><td>' + SYNO.SDS.iCloudSync._T("overview:label_storage") + '</td><td id="ics-ov-size">' + (cs.sizeText || '\u2014') + '</td></tr>' +
            '<tr><td>' + SYNO.SDS.iCloudSync._T("overview:label_last_sync") + '</td><td id="ics-ov-lastsync">' + (cs.lastSyncText || '\u2014') + '</td></tr>' +
            '<tr><td>' + SYNO.SDS.iCloudSync._T("overview:label_check") + '</td><td id="ics-ov-check">' + (cs.checkText || '\u2014') + '</td></tr>' +
            '<tr><td>' + SYNO.SDS.iCloudSync._T("overview:label_file_check") + '</td><td id="ics-ov-filecheck">\u2014</td></tr>' +
            '<tr id="ics-ov-warnings-row" style="display:none;"><td>' + SYNO.SDS.iCloudSync._T("overview:label_warnings") + '</td><td id="ics-ov-warnings" style="color:#b8860b;"></td></tr>' +
            '</table>' +
            '</div>' +
            '</div>';

        this.body.update(html);

        // Attach native click handlers directly on the rendered links.
        // body.update() replaces innerHTML so we re-attach every render.
        setTimeout(function () {
            var bodyEl = self.body && self.body.dom;
            if (!bodyEl) return;
            var syncEl = bodyEl.querySelector("#ics-sync-now-btn");
            if (syncEl) {
                syncEl.onclick = function (ev) {
                    ev.preventDefault();
                    self._startSync();
                    return false;
                };
            }
            var reauthEl = bodyEl.querySelector("#ics-reauth-btn");
            if (reauthEl) {
                reauthEl.onclick = function (ev) {
                    ev.preventDefault();
                    var data = self.currentAccountData;
                    if (!data) return false;
                    var wizard = new SYNO.SDS.iCloudSync.AccountWizard({
                        owner: self.appWin,
                        appWin: self.appWin,
                        accountList: self.appWin.accountList,
                        reAuthAccountId: data.id,
                        reAuthAppleId: data.apple_id
                    });
                    wizard.show();
                    return false;
                };
            }
        }, 0);

        // Load sync stats from manifest
        if (accountData.status === "authenticated") {
            this.appWin.apiRequest("sync", {
                action: "status",
                account_id: accountData.id
            }, function (success, data) {
                if (!success || !data) return;
                var syncing0 = (data.status === "syncing" || data.status === "starting");
                // Push initial syncing state to settings + albums so their
                // banners reflect reality immediately, before the poll loop
                // takes over.
                if (self.appWin && self.appWin.detailPanel) {
                    var dp0 = self.appWin.detailPanel;
                    if (dp0.settingsTab && dp0.settingsTab.setSyncRunning) {
                        dp0.settingsTab.setSyncRunning(syncing0);
                    }
                    if (dp0.folderTab && dp0.folderTab.setSyncRunning) {
                        dp0.folderTab.setSyncRunning(syncing0);
                    }
                    if (dp0.albumTab && dp0.albumTab.setSyncRunning) {
                        dp0.albumTab.setSyncRunning(syncing0);
                    }
                }
                // If a sync is already running (started by the scheduler or a
                // previous UI session), switch into the syncing view and poll.
                if (syncing0) {
                    self._pollSyncStatus(accountData.id);
                } else {
                    if (pendingSyncError && data.status === "error") {
                        self._showSyncError(pendingSyncError);
                    }
                    self._watchForSync(accountData.id);
                }
                // Also check if a move is active.
                self._pollMoveStatus(accountData.id, true);
                self._updateStatsFromData(data);
                self._loadFileCheck(accountData.id);
            });
        }
    },

    // Check of the synced files on request (missing, empty, wrong size)
    _loadFileCheck: function (accountId, action) {
        var self = this;
        this.appWin.apiRequest("check", { action: action || "status", account_id: accountId }, function (success, data, errMsg) {
            if (self.isDestroyed || !self.currentAccountData || self.currentAccountData.id !== accountId) return;
            self._showFileCheck(accountId, success ? data : null, errMsg);
        });
    },

    _showFileCheck: function (accountId, data, errMsg) {
        var self = this, T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode;
        var el = Ext.get("ics-ov-filecheck");
        if (!el) return;
        if (this._fileCheckTimer) clearTimeout(this._fileCheckTimer);
        this._fileCheckTimer = null;
        if (data && data.status === "running") {
            el.update(enc(T("overview:file_check_running", [data.checked || 0, data.total || 0])));
            this._fileCheckTimer = setTimeout(function () { self._loadFileCheck(accountId); }, 2000);
            return;
        }
        var text = "", bad = false;
        if (!data) {
            text = errMsg || "";
            bad = true;
        } else if (data.status === "error") {
            text = T("overview:file_check_failed");
            bad = true;
        } else if (data.status === "done") {
            bad = (data.missing || 0) + (data.empty || 0) + (data.size || 0) > 0;
            text = this._formatDate(data.finished_at) + ": " + (bad
                ? T("overview:file_check_problems", [data.checked, data.missing, data.empty, data.size])
                : T("overview:file_check_ok", [data.checked]));
        }
        el.update((text ? '<span' + (bad ? ' style="color:#b8860b;"' : '') + '>' + enc(text) + '</span> — ' : '') +
            '<a href="#" id="ics-file-check-link" style="color:#057feb;text-decoration:underline;">' +
            T("overview:btn_file_check") + '</a>');
        document.getElementById("ics-file-check-link").onclick = function (e) {
            e.preventDefault();
            self._loadFileCheck(accountId, "start");
        };
    },

    // While idle, check every 30s whether the scheduler started a sync —
    // otherwise the overview only noticed it after reopening the app.
    _watchForSync: function (accountId) {
        var self = this;
        if (this._idleWatchTimer) clearTimeout(this._idleWatchTimer);
        this._idleWatchTimer = setTimeout(function () {
            self._idleWatchTimer = null;
            if (self.isDestroyed || !self.currentAccountData ||
                self.currentAccountData.id !== accountId || self._syncPollTimer) return;
            self.appWin.apiRequest("sync", {
                action: "status",
                account_id: accountId
            }, function (success, data) {
                if (self.isDestroyed || !self.currentAccountData ||
                    self.currentAccountData.id !== accountId) return;
                if (success && data && (data.status === "syncing" || data.status === "starting")) {
                    self._pollSyncStatus(accountId);
                } else {
                    self._watchForSync(accountId);
                }
            });
        }, 30000);
    },

    _setSyncingState: function (title, subtitle) {
        var self = this;
        // Update the status card in-place to show syncing state
        var iconEl = this.body.dom.querySelector(".ics-status-icon");
        var titleEl = this.body.dom.querySelector(".ics-status-title");
        var subtitleEl = Ext.get("ics-ov-subtitle");
        var syncBtn = Ext.get("ics-sync-now-btn");
        var stopBtn = Ext.get("ics-stop-sync-btn");

        if (iconEl) iconEl.className = "ics-status-icon ics-icon-syncing";
        if (titleEl) titleEl.innerHTML = title;
        if (subtitleEl) subtitleEl.update(subtitle);

        // Ensure the progress bar element exists just above the button row.
        var progEl = Ext.get("ics-sync-progress");
        if (!progEl) {
            var btnRow = this.body.dom.querySelector(".ics-ov-btn-row");
            if (btnRow && btnRow.parentNode) {
                var wrap = document.createElement("div");
                wrap.id = "ics-sync-progress";
                wrap.style.cssText = "margin:8px 0;display:none;";
                wrap.innerHTML =
                    '<div style="background:#e5e7eb;border-radius:4px;height:8px;overflow:hidden;">' +
                      '<div class="ics-sync-progress-fill" style="background:#2a84ff;height:100%;width:0%;transition:width .3s;"></div>' +
                    '</div>' +
                    '<div class="ics-sync-progress-text" style="font-size:12px;color:#888;margin-top:4px;"></div>';
                btnRow.parentNode.insertBefore(wrap, btnRow);
            }
        }

        // Hide sync button, show stop button
        if (syncBtn) syncBtn.dom.style.display = "none";
        if (!stopBtn) {
            // Create stop button next to sync button
            var container = this.body.dom.querySelector(".ics-ov-btn-row");
            if (container) {
                var stopHtml = '<a href="#" id="ics-stop-sync-btn" class="ics-ov-action-btn ics-btn-red">' + SYNO.SDS.iCloudSync._T("overview:btn_stop_sync") + '</a>';
                var tmpEl = document.createElement("span");
                tmpEl.innerHTML = stopHtml;
                container.appendChild(tmpEl.firstChild);
                stopBtn = Ext.get("ics-stop-sync-btn");
            }
        }
        if (stopBtn) {
            stopBtn.dom.style.display = "";
            // Preserve the "Wird abgebrochen..." state if a stop was already
            // requested — the 3s poll would otherwise reset button text/class
            // back to "Abbrechen" while the runner is still winding down.
            if (this._stopRequested) {
                stopBtn.dom.innerHTML = SYNO.SDS.iCloudSync._T("overview:status_stopping");
                stopBtn.dom.className = "ics-ov-action-btn ics-btn-disabled";
            } else {
                stopBtn.removeAllListeners();
                stopBtn.on("click", function (e) {
                    e.preventDefault();
                    self._stopSync();
                });
            }
        }
    },

    // Error of a photo sync, in the user's language; a target folder the
    // package may not write to gets the same "grant access" button as Drive
    _showSyncError: function (data) {
        var self = this, T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode;
        var html = enc(SYNO.SDS.iCloudSync.errText(data.error_key, data.error_args, data.error));
        var target = data.error_key === "target_not_writable" ? (data.error_args || [])[0] : null;
        if (target) {
            html += '<div style="margin-top: 10px;"><a href="#" id="ics-grant-btn" class="ics-ov-action-btn ics-btn-blue">' +
                T("drive:btn_grant") + '</a></div>';
        }
        this._setErrorState(T("overview:status_error"), html);
        var btn = target && Ext.get("ics-grant-btn");
        if (btn) {
            btn.on("click", function (e) {
                e.preventDefault();
                SYNO.SDS.iCloudSync.ensureWritable(self.appWin, target, function (ok) {
                    if (ok && self._startSync) self._startSync();
                });
            });
        }
    },

    _setErrorState: function (title, subtitle) {
        var iconEl = this.body.dom.querySelector(".ics-status-icon");
        var titleEl = this.body.dom.querySelector(".ics-status-title");
        var subtitleEl = Ext.get("ics-ov-subtitle");
        var syncBtn = Ext.get("ics-sync-now-btn");
        var stopBtn = Ext.get("ics-stop-sync-btn");

        if (iconEl) iconEl.className = "ics-status-icon ics-icon-err";
        if (titleEl) titleEl.innerHTML = title;
        if (subtitleEl) subtitleEl.update(subtitle);

        // Show sync button again, hide stop button
        if (syncBtn) syncBtn.dom.style.display = "";
        if (stopBtn) stopBtn.dom.style.display = "none";
    },

    _reloadCurrentAccount: function () {
        var accountId = this.currentAccountData && this.currentAccountData.id;
        if (!accountId) return;
        this.appWin.accountList.refreshAccounts(accountId);
    },

    _setIdleState: function (title, subtitle) {
        var iconEl = this.body.dom.querySelector(".ics-status-icon");
        var titleEl = this.body.dom.querySelector(".ics-status-title");
        var subtitleEl = Ext.get("ics-ov-subtitle");
        var syncBtn = Ext.get("ics-sync-now-btn");
        var stopBtn = Ext.get("ics-stop-sync-btn");
        var progWrap = Ext.get("ics-sync-progress");

        if (iconEl) iconEl.className = "ics-status-icon ics-icon-ok";
        if (titleEl) titleEl.innerHTML = title;
        if (subtitleEl) subtitleEl.update(subtitle);

        if (syncBtn) syncBtn.dom.style.display = "";
        if (stopBtn) stopBtn.dom.style.display = "none";
        if (progWrap) progWrap.dom.style.display = "none";
    },

    _setWarningState: function (title, warnings) {
        var self = this;
        var iconEl = this.body.dom.querySelector(".ics-status-icon");
        var titleEl = this.body.dom.querySelector(".ics-status-title");
        var subtitleEl = Ext.get("ics-ov-subtitle");
        var syncBtn = Ext.get("ics-sync-now-btn");
        var stopBtn = Ext.get("ics-stop-sync-btn");
        var progWrap = Ext.get("ics-sync-progress");

        if (iconEl) iconEl.className = "ics-status-icon ics-icon-warn";
        if (titleEl) titleEl.innerHTML = title;
        if (subtitleEl) {
            var warnHtml = '<span style="color:#b8860b;">' +
                Ext.util.Format.htmlEncode(warnings.join("; ")) +
                '</span> — <a href="#" id="ics-warn-log-link" style="color:#057feb;text-decoration:underline;">' +
                SYNO.SDS.iCloudSync._T("overview:link_show_log") + '</a>';
            subtitleEl.update(warnHtml);
            var logLink = document.getElementById("ics-warn-log-link");
            if (logLink) {
                logLink.onclick = function (e) {
                    e.preventDefault();
                    self.appWin.accountList.select("log");
                };
            }
        }

        if (syncBtn) syncBtn.dom.style.display = "";
        if (stopBtn) stopBtn.dom.style.display = "none";
        if (progWrap) progWrap.dom.style.display = "none";
    },

    _updateStatsFromData: function (data) {
        if (!data || !data.manifest) return;
        var self = this;
        var m = data.manifest;
        var syncedText = m.total_synced > 0 ? SYNO.SDS.iCloudSync._T("overview:items_synced", [m.total_synced.toLocaleString("de-DE")]) : SYNO.SDS.iCloudSync._T("overview:not_yet_synced");
        var sizeText = this._formatSize(m.total_size);
        // The end of the last run, like on the Drive page — not the time
        // the newest photo arrived
        var lastSyncText = this._formatDate(data.finished_at || m.last_sync);
        var checkText = SYNO.SDS.iCloudSync.intervalText(data.sync_interval_hours);

        this._cachedStats = {
            syncedText: syncedText,
            sizeText: sizeText,
            lastSyncText: lastSyncText,
            checkText: checkText
        };

        var el;
        el = Ext.get("ics-ov-synced");
        if (el) el.update(syncedText);
        el = Ext.get("ics-ov-size");
        if (el) el.update(sizeText);
        el = Ext.get("ics-ov-lastsync");
        if (el) el.update(lastSyncText);
        el = Ext.get("ics-ov-check");
        if (el) el.update(checkText);

        var warnRow = document.getElementById("ics-ov-warnings-row");
        var warnEl = Ext.get("ics-ov-warnings");
        var hasWarnings = (data.warnings && data.warnings.length > 0) || (data.failed_photos > 0);
        if (warnRow && warnEl) {
            if (hasWarnings) {
                var warnList = SYNO.SDS.iCloudSync.warnTexts(data);
                if (data.failed_photos > 0 && warnList.length === 0) {
                    warnList.push(SYNO.SDS.iCloudSync._T("errors:failed_files", [data.failed_photos]));
                }
                warnRow.style.display = "";
                warnEl.update(Ext.util.Format.htmlEncode(warnList.join("; ")) +
                    ' — <a href="#" id="ics-warn-log-link2" style="color:#057feb;text-decoration:underline;">' +
                    SYNO.SDS.iCloudSync._T("overview:link_show_log") + '</a>');
                var logLink2 = document.getElementById("ics-warn-log-link2");
                if (logLink2) {
                    logLink2.onclick = function (e) {
                        e.preventDefault();
                        self.appWin.accountList.select("log");
                    };
                }
            } else {
                warnRow.style.display = "none";
            }
        }
    },

    _refreshStats: function (accountId) {
        var self = this;
        this.appWin.apiRequest("sync", {
            action: "status",
            account_id: accountId
        }, function (success, data) {
            if (!success || !data) return;
            self._updateStatsFromData(data);
        });
    },

    _startSync: function () {
        var self = this;
        if (!this.currentAccountData) return;
        var accountId = this.currentAccountData.id;

        this._setSyncingState(SYNO.SDS.iCloudSync._T("overview:status_syncing"), SYNO.SDS.iCloudSync._T("overview:status_starting"));

        this.appWin.apiRequest("sync", {
            action: "start",
            account_id: accountId
        }, function (success, data, errMsg) {
            if (!success) {
                self._setErrorState(SYNO.SDS.iCloudSync._T("overview:status_error"), Ext.util.Format.htmlEncode(errMsg));
                self._reloadCurrentAccount();
                return;
            }
            self._pollSyncStatus(accountId);
        });
    },

    _stopSync: function () {
        var self = this;
        if (!this.currentAccountData) return;
        var accountId = this.currentAccountData.id;

        this._stopRequested = true;
        var stopBtn = Ext.get("ics-stop-sync-btn");
        if (stopBtn) {
            stopBtn.dom.innerHTML = SYNO.SDS.iCloudSync._T("overview:status_stopping");
            stopBtn.dom.className = "ics-ov-action-btn ics-btn-disabled";
            stopBtn.removeAllListeners();
        }

        this.appWin.apiRequest("sync", {
            action: "stop",
            account_id: accountId
        }, function () {
            // Force an immediate status refresh so the button doesn't stay
            // stuck on "Wird abgebrochen..." if the sync already finished or
            // responds late. The poll handles the transition to stopped/complete.
            self._pollSyncStatus(accountId);
        });
    },

    _pollSyncStatus: function (accountId) {
        var self = this;
        if (this._syncPollTimer) {
            clearTimeout(this._syncPollTimer);
            this._syncPollTimer = null;
        }
        if (this._idleWatchTimer) {
            clearTimeout(this._idleWatchTimer);
            this._idleWatchTimer = null;
        }

        this.appWin.apiRequest("sync", {
            action: "status",
            account_id: accountId
        }, function (success, data) {
            if (!success || !data) return;

            var syncing = (data.status === "syncing" || data.status === "starting");

            // Only push the syncing flag to settings + albums if we are
            // still viewing the account that this poll belongs to.
            // Otherwise switching to account B while account A syncs
            // would lock B's UI.
            var isCurrentAccount = self.currentAccountData && self.currentAccountData.id === accountId;
            if (isCurrentAccount && self.appWin && self.appWin.detailPanel) {
                var dp = self.appWin.detailPanel;
                if (dp.settingsTab && dp.settingsTab.setSyncRunning) {
                    dp.settingsTab.setSyncRunning(syncing);
                }
                if (dp.folderTab && dp.folderTab.setSyncRunning) {
                    dp.folderTab.setSyncRunning(syncing);
                }
                if (dp.albumTab && dp.albumTab.setSyncRunning) {
                    dp.albumTab.setSyncRunning(syncing);
                }
            }

            // Show "Nächster Sync" in the subtitle when not actively syncing
            if (!syncing && data.next_scheduled_run) {
                var subEl = Ext.get("ics-ov-subtitle");
                if (subEl) {
                    var whenText = SYNO.SDS.iCloudSync.whenText(data.next_scheduled_run);
                    var existingHtml = subEl.dom.innerHTML || "";
                    var marker = SYNO.SDS.iCloudSync._T("overview:label_next_sync");
                    if (existingHtml.indexOf(marker) === -1) {
                        subEl.dom.innerHTML = existingHtml + '<br><span style="color:#888;font-size:12px;">' + marker + ' ' + Ext.util.Format.htmlEncode(whenText) + '</span>';
                    }
                }
            }

            if (syncing) {
                var processed = (data.synced_photos || 0) + (data.skipped_photos || 0) + (data.failed_photos || 0);
                var pct = 0;
                var progressText = "";
                var statusMsg = SYNO.SDS.iCloudSync._T("overview:status_files_syncing");
                if (data.total_photos > 0) {
                    pct = Math.min(100, Math.round(processed * 100 / data.total_photos));
                    var failed = data.failed_photos || 0;
                    if (failed > 0) {
                        progressText = SYNO.SDS.iCloudSync._T("overview:progress_files_failed", [pct, processed, data.total_photos, failed]);
                    } else {
                        progressText = SYNO.SDS.iCloudSync._T("overview:progress_files", [pct, processed, data.total_photos]);
                    }
                    if (data.current_album) progressText += " (" + (data.current_album === "@free_icloud"
                        ? SYNO.SDS.iCloudSync._T("free:progress") : data.current_album) + ")";
                    statusMsg = progressText;
                }
                // Downloading pauses while an album's files go to Immich
                var up = data.immich;
                if (up) {
                    var fmtSize = SYNO.SDS.iCloudSync.Drive.fmtSize;
                    pct = up.bytes_total > 0 ? Math.min(100, Math.floor(up.bytes_done * 100 / up.bytes_total)) : 0;
                    progressText = SYNO.SDS.iCloudSync._T("overview:progress_immich", [pct, up.done.toLocaleString("de-DE"),
                        up.total.toLocaleString("de-DE"), fmtSize(up.bytes_done), fmtSize(up.bytes_total), up.album]);
                    if (up.seconds_left !== null) {
                        progressText += " " + SYNO.SDS.iCloudSync._T("overview:progress_immich_left",
                            [SYNO.SDS.iCloudSync.whenText(Math.floor(Date.now() / 1000) + up.seconds_left)]);
                    }
                    statusMsg = progressText;
                }
                // Keep the status card's subtitle empty — the progress bar
                // below holds the detailed state, so the subtitle duplicating
                // it is just noise.
                self._setSyncingState(SYNO.SDS.iCloudSync._T("overview:status_syncing"), "");
                self.appWin.statusBar.body.update(Ext.util.Format.htmlEncode(statusMsg));
                // Warnings of the running sync, e.g. too little free space
                self._updateStatsFromData(data);

                var progWrap = Ext.get("ics-sync-progress");
                if (progWrap) {
                    if (data.total_photos > 0 || up) {
                        progWrap.dom.style.display = "";
                        var fill = progWrap.dom.querySelector(".ics-sync-progress-fill");
                        var ptxt = progWrap.dom.querySelector(".ics-sync-progress-text");
                        if (fill) fill.style.width = pct + "%";
                        if (ptxt) ptxt.innerHTML = Ext.util.Format.htmlEncode(progressText);
                    } else {
                        progWrap.dom.style.display = "none";
                    }
                }
                self._syncPollTimer = setTimeout(function () {
                    self._pollSyncStatus(accountId);
                }, 3000);
            } else if (data.status === "complete") {
                self._stopRequested = false;
                var pw = Ext.get("ics-sync-progress"); if (pw) pw.dom.style.display = "none";
                var hasWarnings = (data.warnings && data.warnings.length > 0) || (data.failed_photos > 0);
                if (hasWarnings) {
                    var warnList = SYNO.SDS.iCloudSync.warnTexts(data);
                    if (data.failed_photos > 0 && warnList.length === 0) {
                        warnList.push(SYNO.SDS.iCloudSync._T("errors:failed_files", [data.failed_photos]));
                    }
                    self.appWin.statusBar.body.update(SYNO.SDS.iCloudSync._T("overview:status_complete_warnings"));
                    self._setWarningState(
                        SYNO.SDS.iCloudSync._T("overview:status_complete_warnings"),
                        warnList
                    );
                } else {
                    self.appWin.statusBar.body.update(SYNO.SDS.iCloudSync._T("status:ready"));
                    self._setIdleState(
                        SYNO.SDS.iCloudSync._T("overview:status_uptodate"),
                        SYNO.SDS.iCloudSync._T("overview:status_connected")
                    );
                }
                self._refreshStats(accountId);
                self._watchForSync(accountId);
            } else if (data.status === "error") {
                self._stopRequested = false;
                var pw2 = Ext.get("ics-sync-progress"); if (pw2) pw2.dom.style.display = "none";
                self._showSyncError(data);
                self.appWin.statusBar.body.update(SYNO.SDS.iCloudSync._T("overview:status_sync_failed"));
                // Re-fetch account list so the UI picks up status changes
                // (e.g. re_auth_needed after token expiry).  After refreshing
                // the store, reload the current account's detail view so the
                // connection info and reauth button reflect the new state.
                // The reload re-renders the card, so keep the error to
                // re-apply it there (it was wiped right away before).
                self._pendingSyncError = data;
                self._reloadCurrentAccount();
            } else if (data.status === "stopped") {
                self._stopRequested = false;
                var pw3 = Ext.get("ics-sync-progress"); if (pw3) pw3.dom.style.display = "none";
                self.appWin.statusBar.body.update(SYNO.SDS.iCloudSync._T("overview:status_sync_stopped"));
                self._setIdleState(
                    SYNO.SDS.iCloudSync._T("overview:status_sync_stopped"),
                    SYNO.SDS.iCloudSync._T("overview:status_connected")
                );
                self._refreshStats(accountId);
                self._watchForSync(accountId);
            }
        });
    },

    _pollMoveStatus: function (accountId, quietIfIdle) {
        var self = this;
        if (this._movePollTimer) clearTimeout(this._movePollTimer);

        this.appWin.apiRequest("move", {
            action: "status",
            account_id: accountId
        }, function (success, data) {
            if (!success || !data) return;
            var moving = (data.status === "moving" || data.status === "starting");

            if (moving) {
                var processed = (data.moved_files || 0) + (data.failed_files || 0);
                var total = data.total_files || 0;
                var pct = total > 0 ? Math.min(100, Math.round(processed * 100 / total)) : 0;
                var txt = SYNO.SDS.iCloudSync._T("overview:status_move_preparing");
                if (total > 0) {
                    txt = SYNO.SDS.iCloudSync._T("overview:progress_moved_files", [pct, processed.toLocaleString("de-DE"), total.toLocaleString("de-DE")]);
                    if (data.current_file) {
                        txt += " (" + Ext.util.Format.htmlEncode(data.current_file) + ")";
                    }
                }
                self._setMovingState(SYNO.SDS.iCloudSync._T("overview:status_moving"), "");
                self.appWin.statusBar.body.update(txt);

                var progWrap = Ext.get("ics-sync-progress");
                if (progWrap) {
                    progWrap.dom.style.display = total > 0 ? "" : "none";
                    var fill = progWrap.dom.querySelector(".ics-sync-progress-fill");
                    var ptxt = progWrap.dom.querySelector(".ics-sync-progress-text");
                    if (fill) fill.style.width = pct + "%";
                    if (ptxt) ptxt.innerHTML = Ext.util.Format.htmlEncode(txt);
                }
                self._movePollTimer = setTimeout(function () {
                    self._pollMoveStatus(accountId);
                }, 2000);
            } else if (data.status === "complete") {
                self._moveStopRequested = false;
                var pw = Ext.get("ics-sync-progress"); if (pw) pw.dom.style.display = "none";
                if (!quietIfIdle) {
                    self.appWin.statusBar.body.update(SYNO.SDS.iCloudSync._T("overview:status_move_complete"));
                    SYNO.SDS.iCloudSync._showMsg(
                        SYNO.SDS.iCloudSync._T("overview:status_move_complete"),
                        SYNO.SDS.iCloudSync._T("overview:msg_files_moved", [(data.moved_files || 0).toLocaleString("de-DE")]) +
                        (data.failed_files ? "<br>" + SYNO.SDS.iCloudSync._T("overview:msg_move_errors", [data.failed_files]) : ""),
                        "info"
                    );
                }
                self._setIdleState(
                    SYNO.SDS.iCloudSync._T("overview:status_uptodate"),
                    SYNO.SDS.iCloudSync._T("overview:status_connected")
                );
                self._refreshStats(accountId);
            } else if (data.status === "error") {
                self._moveStopRequested = false;
                var pw2 = Ext.get("ics-sync-progress"); if (pw2) pw2.dom.style.display = "none";
                if (!quietIfIdle) {
                    self._setErrorState(SYNO.SDS.iCloudSync._T("overview:error_move_failed"),
                        Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync.errText(data.error_key, data.error_args, data.error)));
                }
            } else if (data.status === "stopped") {
                self._moveStopRequested = false;
                var pw3 = Ext.get("ics-sync-progress"); if (pw3) pw3.dom.style.display = "none";
                if (!quietIfIdle) {
                    self.appWin.statusBar.body.update(SYNO.SDS.iCloudSync._T("overview:status_move_cancelled"));
                }
                self._setIdleState(
                    SYNO.SDS.iCloudSync._T("overview:status_uptodate"),
                    SYNO.SDS.iCloudSync._T("overview:status_connected")
                );
                self._refreshStats(accountId);
            }
        });
    },

    _setMovingState: function (title, subtitle) {
        var self = this;
        var iconEl = this.body.dom.querySelector(".ics-status-icon");
        var titleEl = this.body.dom.querySelector(".ics-status-title");
        var subtitleEl = Ext.get("ics-ov-subtitle");
        var syncBtn = Ext.get("ics-sync-now-btn");
        var stopBtn = Ext.get("ics-stop-sync-btn");

        if (iconEl) iconEl.className = "ics-status-icon ics-icon-syncing";
        if (titleEl) titleEl.innerHTML = title;
        if (subtitleEl) subtitleEl.update(subtitle);

        var progEl = Ext.get("ics-sync-progress");
        if (!progEl) {
            var btnRow = this.body.dom.querySelector(".ics-ov-btn-row");
            if (btnRow && btnRow.parentNode) {
                var wrap = document.createElement("div");
                wrap.id = "ics-sync-progress";
                wrap.style.cssText = "margin:8px 0;display:none;";
                wrap.innerHTML =
                    '<div style="background:#e5e7eb;border-radius:4px;height:8px;overflow:hidden;">' +
                      '<div class="ics-sync-progress-fill" style="background:#2a84ff;height:100%;width:0%;transition:width .3s;"></div>' +
                    '</div>' +
                    '<div class="ics-sync-progress-text" style="font-size:12px;color:#888;margin-top:4px;"></div>';
                btnRow.parentNode.insertBefore(wrap, btnRow);
            }
        }

        if (syncBtn) syncBtn.dom.style.display = "none";
        if (!stopBtn) {
            var container = this.body.dom.querySelector(".ics-ov-btn-row");
            if (container) {
                var stopHtml = '<a href="#" id="ics-stop-sync-btn" class="ics-ov-action-btn ics-btn-red">' + SYNO.SDS.iCloudSync._T("overview:btn_stop_sync") + '</a>';
                var tmpEl = document.createElement("span");
                tmpEl.innerHTML = stopHtml;
                container.appendChild(tmpEl.firstChild);
                stopBtn = Ext.get("ics-stop-sync-btn");
            }
        }
        if (stopBtn) {
            stopBtn.dom.style.display = "";
            if (this._moveStopRequested) {
                stopBtn.dom.innerHTML = SYNO.SDS.iCloudSync._T("overview:status_stopping");
                stopBtn.dom.className = "ics-ov-action-btn ics-btn-disabled";
            } else {
                stopBtn.removeAllListeners();
                stopBtn.on("click", function (e) {
                    e.preventDefault();
                    self._stopMove();
                });
            }
        }
    },

    _stopMove: function () {
        var self = this;
        if (!this.currentAccountData) return;
        var accountId = this.currentAccountData.id;
        this._moveStopRequested = true;
        var stopBtn = Ext.get("ics-stop-sync-btn");
        if (stopBtn) {
            stopBtn.dom.innerHTML = SYNO.SDS.iCloudSync._T("overview:status_stopping");
            stopBtn.dom.className = "ics-ov-action-btn ics-btn-disabled";
            stopBtn.removeAllListeners();
        }
        this.appWin.apiRequest("move", {
            action: "stop",
            account_id: accountId
        }, function () {
            self._pollMoveStatus(accountId);
        });
    }
});

// --- Album Tab (List + Photo Grid) ---
Ext.define("SYNO.SDS.iCloudSync.AlbumGrid", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this;
        this.currentAccountId = null;
        this.syncConfig = {};  // loaded sync config for current account

        // Structured data from API: { libraries: [...] }
        this._treeData = { libraries: [] };
        this._collapsedLibraries = {};
        // Folders start collapsed so large libraries stay navigable (#54);
        // expanded ones are remembered per browser.
        this._expandedFolders = {};
        try {
            this._expandedFolders = JSON.parse(window.localStorage.getItem("icps.expandedFolders") || "{}") || {};
        } catch (e) {}

        // Album list store — flat rows including library_header separators.
        // "key" identifies an album (folder path + name, #81); "name" is
        // only the display name and repeats across folders.
        this.albumStore = new Ext.data.JsonStore({
            fields: ["key", "name", "type", "photo_count", "parent_folder", "library", {name: "sync_enabled", type: "boolean", defaultValue: false}],
            data: []
        });

        // Album list (left side) with sync checkbox
        this.albumListView = new Ext.grid.GridPanel({
            store: this.albumStore,
            hideHeaders: true,
            cls: "ics-album-grid",
            columns: [
                {
                    id: "ics-sync-check",
                    dataIndex: "sync_enabled",
                    width: 30,
                    renderer: function (val, meta, record) {
                        if (record.get("type") === "library_header") return "";
                        if (record.get("type") === "folder") {
                            var state = self._getFolderCheckState(self._folderPath(record), record.get("library"));
                            var cls = state === "all" ? "syno-ux-checkbox-checked"
                                    : state === "some" ? "syno-ux-checkbox-indeterminate"
                                    : "syno-ux-checkbox";
                            return '<div class="' + cls + '" style="width: 16px; height: 16px; margin: 2px auto 0;"></div>';
                        }
                        var cls = val ? "syno-ux-checkbox-checked" : "syno-ux-checkbox";
                        return '<div class="' + cls + '" style="width: 16px; height: 16px; margin: 2px auto 0;"></div>';
                    }
                },
                {
                    dataIndex: "name", id: "ics-album-name",
                    renderer: function (val, meta, record) {
                        var type = record.get("type");
                        if (type === "library_header") {
                            var libId = record.get("library");
                            var collapsed = !!self._collapsedLibraries[libId];
                            var arrowCls = "ics-library-arrow" + (collapsed ? " collapsed" : "");
                            meta.attr = 'style="padding: 0;"';
                            return '<div style="font-weight: 600; font-size: 13px; padding: 6px 0;">' +
                                   '<span class="' + arrowCls + '"></span>' +
                                   '<span class="ics-nav-ico ics-nav-ico-photos" style="display:inline-block;width:16px;height:16px;background-size:16px;vertical-align:middle;margin-right:6px;"></span>' +
                                   Ext.util.Format.htmlEncode(val) + '</div>';
                        }
                        var parentFolder = record.get("parent_folder") || "";
                        var depth = parentFolder ? parentFolder.split("/").length : 0;
                        var icon = type === "shared" ? "👥" : type === "smart" ? "☆" : "📁";
                        if (type === "folder") {
                            var expanded = self._isFolderExpanded(record.get("library"), self._folderPath(record));
                            icon = '<span class="ics-library-arrow' + (expanded ? "" : " collapsed") + '"></span>' + icon;
                        }
                        var count = record.get("photo_count");
                        var countStr = type === "folder" ? ""
                            : (count < 0) ? '<span style="color: #ccc;">…</span>'
                            : count.toLocaleString("de-DE");
                        var indent = depth > 0 ? "padding-left: " + (depth * 20) + "px; " : "";
                        return '<span style="' + indent + 'font-size: 13px; line-height: 22px;">' + icon + ' ' +
                               Ext.util.Format.htmlEncode(val) +
                               '</span><span style="float: right; color: #999; font-size: 12px; line-height: 22px;">' +
                               countStr + '</span>';
                    }
                }
            ],
            autoExpandColumn: "ics-album-name",
            border: false,
            listeners: {
                cellclick: function (grid, rowIndex, colIndex, e) {
                    var record = self.albumStore.getAt(rowIndex);
                    if (!record) return;
                    if (record.get("type") === "library_header") {
                        var libId = record.get("library");
                        self._collapsedLibraries[libId] = !self._collapsedLibraries[libId];
                        self._refreshGrid();
                        return;
                    }
                    // Column 0 = checkbox
                    if (colIndex === 0) {
                        if (self._syncRunning) return;
                        if (record.get("type") === "folder") {
                            self._toggleFolderSync(self._folderPath(record), record.get("library"));
                            return;
                        }
                        var newVal = !record.get("sync_enabled");
                        record.set("sync_enabled", newVal);
                        record.commit();
                        self._setAlbumSyncEnabled(record.get("key"), record.get("library"), newVal);
                        self._toggleAlbumSync(record.get("key"), newVal, record.get("type"), record.get("library"));
                        self._refreshFolderCheckboxes(record.get("parent_folder"), record.get("library"));
                    } else {
                        if (record.get("type") === "folder") {
                            self._toggleFolderExpanded(record.get("library"), self._folderPath(record));
                            return;
                        }
                        self._selectedAlbum = record.get("key");
                        self._selectedLibrary = record.get("library");
                        self.loadPhotos(record.get("key"), record.get("library"));
                    }
                }
            }
        });

        // Photo thumbnail area with top toolbar (sort) and bottom bar (size slider).
        this.photoSortCombo = new SYNO.ux.ComboBox({
            store: new Ext.data.ArrayStore({
                fields: ["val", "label"],
                data: [["DESCENDING", SYNO.SDS.iCloudSync._T("album:sort_newest")], ["ASCENDING", SYNO.SDS.iCloudSync._T("album:sort_oldest")]]
            }),
            displayField: "label", valueField: "val",
            mode: "local", triggerAction: "all", editable: false,
            value: "DESCENDING", width: 160,
            listeners: {
                select: function () {
                    if (self._photoView && self._photoView.album) {
                        self.loadPhotos(self._photoView.album, self._photoView.libraryId);
                    }
                }
            }
        });

        this._thumbSize = 120;
        this.photoSizeSlider = new Ext.BoxComponent({
            width: 150, height: 22,
            autoEl: {
                tag: "input", type: "range",
                min: "60", max: "240", step: "20", value: "120",
                style: "width:150px;vertical-align:middle;cursor:pointer;"
            },
            listeners: {
                afterrender: function (c) {
                    c.el.on("input", function () {
                        var v = parseInt(c.el.dom.value, 10) || 120;
                        self._thumbSize = v;
                        self._applyThumbSize(v);
                    });
                }
            }
        });
        this.photoSizeSlider.getValue = function () { return self._thumbSize; };

        // Cross-album cart. Keyed by photo.id -- each entry captures everything
        // we need to export later, independent of which album is currently open.
        this._cart = {};

        this.cartBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("album:btn_cart_empty"),
            cls: "ics-cart-btn",
            disabled: true,
            handler: function () { self._openCart(); }
        });
        this.clearCartBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("album:btn_clear_cart"),
            disabled: true,
            handler: function () { self._clearCart(); }
        });

        this.photoPanel = new Ext.Panel({
            region: "center",
            autoScroll: true,
            border: false,
            bodyStyle: "padding: 8px; background: #f9f9f9;",
            tbar: [
                { xtype: "tbspacer", width: 4 },
                this.cartBtn,
                this.clearCartBtn,
                "->",
                { xtype: "tbtext", text: SYNO.SDS.iCloudSync._T("album:label_sort"), style: "padding-right:6px;" },
                this.photoSortCombo,
                { xtype: "tbspacer", width: 4 }
            ],
            bbar: [
                "->",
                { xtype: "tbtext", text: SYNO.SDS.iCloudSync._T("album:label_size"), style: "padding-right:6px;" },
                this.photoSizeSlider
            ],
            html: '<div style="text-align: center; padding: 40px; color: #999;">' + SYNO.SDS.iCloudSync._T("album:empty_state") + '</div>'
        });

        // View state for lazy-loading.
        this._photoView = null;
        this._photoViewGen = 0;

        // Inline banner shown while a sync is running. The album sync toggle
        // is rejected by the backend during a sync, so we surface that here.
        // Fixed height + explicit show/hide via setHeight so the layout below
        // doesn't keep an empty gap when the banner disappears.
        this.syncBlockedBanner = new Ext.Panel({
            border: false,
            hidden: true,
            height: 36,
            bodyStyle: "background:#fff3cd;border-bottom:1px solid #f0ad4e;padding:8px 14px;font-size:13px;color:#7a5d00;overflow:hidden;",
            html: SYNO.SDS.iCloudSync._T("album:banner_sync_blocked")
        });

        // Progress bar (indeterminate, hidden by default)
        this.progressBar = new Ext.Panel({
            height: 3,
            border: false,
            bodyStyle: "overflow: hidden; background: transparent;",
            html: ''
        });

        // Inject progress bar animation
        if (!document.getElementById("ics-progress-style")) {
            var pStyle = document.createElement("style");
            pStyle.id = "ics-progress-style";
            pStyle.textContent = "@keyframes ics-progress { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }";
            document.head.appendChild(pStyle);
        }

        // Outer layout: vbox so the banner can sit at full width above the
        // album/photo split without taking permanent space when hidden.
        // The inner border-layout container holds album list + photo panel.
        this.albumSplit = new Ext.Container({
            flex: 1,
            layout: "border",
            border: false,
            items: [
                this.progressBar,
                {
                    region: "west",
                    width: 280,
                    split: true,
                    layout: "fit",
                    border: false,
                    items: [this.albumListView]
                },
                this.photoPanel
            ]
        });
        // progressBar already has region; explicitly mark for border layout.
        this.progressBar.region = "north";

        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("tab:albums"),
            layout: "vbox",
            layoutConfig: { align: "stretch" },
            border: false,
            items: [this.syncBlockedBanner, this.albumSplit]
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    setSyncRunning: function (running) {
        if (this._syncRunning === running) return;
        this._syncRunning = running;
        if (this.syncBlockedBanner && this.syncBlockedBanner.setVisible) {
            this.syncBlockedBanner.setVisible(running);
        }
        if (this.doLayout) this.doLayout();
        var el = this.albumListView && this.albumListView.getEl && this.albumListView.getEl();
        if (el) {
            if (running) el.addClass("ics-album-grid-readonly");
            else el.removeClass("ics-album-grid-readonly");
        }
    },

    showProgress: function () {
        if (this.progressBar.body) {
            this.progressBar.body.update('<div style="height: 3px; background: linear-gradient(90deg, #057feb 0%, #6aadea 50%, #057feb 100%); background-size: 200% 100%; animation: ics-progress 1.2s linear infinite;"></div>');
        }
    },

    hideProgress: function () {
        if (this.progressBar.body) {
            this.progressBar.body.update('');
        }
    },

    // ── Grid data building ────────────────────────────────────────────

    _buildStoreData: function () {
        var data = this._treeData;
        var rows = [];
        var libs = data.libraries || [];

        for (var li = 0; li < libs.length; li++) {
            var lib = libs[li];
            var libName = SYNO.SDS.iCloudSync._T({
                shared: "album:library_shared", shared_albums: "album:library_shared_albums"
            }[lib.id] || "album:library_personal");
            rows.push({ name: libName, type: "library_header", photo_count: -1, parent_folder: "", library: lib.id, sync_enabled: false });
            if (!this._collapsedLibraries[lib.id]) {
                var albums = lib.albums || [];
                for (var i = 0; i < albums.length; i++) {
                    var a = albums[i];
                    if (!this._isFolderVisible(lib.id, a.parent_folder || "")) continue;
                    var key = a.key || a.name;
                    rows.push({
                        key: key, name: a.name, type: a.type, photo_count: a.photo_count,
                        parent_folder: a.parent_folder || "", library: lib.id,
                        sync_enabled: this._isAlbumSyncEnabled(key, lib.id)
                    });
                }
            }
        }
        return rows;
    },

    _refreshGrid: function () {
        var self = this;
        // The grid scrolls inside view.scroller, not its body; loadData
        // resets it to the top, so a folder toggle used to jump up (#54).
        var view = this.albumListView.getView();
        var scroller = view && view.scroller ? view.scroller.dom : null;
        var scrollTop = scroller ? scroller.scrollTop : 0;
        var rows = this._buildStoreData();

        this.albumStore.loadData(rows);
        this._applyHeaderStyles(rows);
        if (scroller) scroller.scrollTop = scrollTop;
        // Deferred re-apply in case the view wasn't ready synchronously.
        // The scroll position too: the clicked row's deferred focus
        // (GridView focusEl, reset to the top by loadData) scrolls up again.
        (function () {
            var r = rows;
            setTimeout(function () {
                self._applyHeaderStyles(r);
                if (scroller) scroller.scrollTop = scrollTop;
            }, 50);
        })();
    },

    _applyHeaderStyles: function (rows) {
        var view = this.albumListView.getView();
        if (!view) return;
        for (var i = 0; i < rows.length; i++) {
            if (rows[i].type === "library_header") {
                var rowEl = view.getRow(i);
                if (!rowEl) continue;
                Ext.fly(rowEl).addClass("ics-library-header");
                var cells = rowEl.getElementsByTagName("td");
                if (cells.length >= 2) {
                    cells[0].style.display = "none";
                    cells[1].colSpan = 2;
                }
            }
        }
    },

    // ── Folder expand/collapse (#54) ────────────────────────────────

    _isFolderExpanded: function (libraryId, folderPath) {
        return !!this._expandedFolders[libraryId + "|" + folderPath];
    },

    // A row is shown only if every folder above it is expanded.
    _isFolderVisible: function (libraryId, parentFolder) {
        if (!parentFolder) return true;
        var parts = parentFolder.split("/");
        var path = "";
        for (var i = 0; i < parts.length; i++) {
            path = path ? path + "/" + parts[i] : parts[i];
            if (!this._isFolderExpanded(libraryId, path)) return false;
        }
        return true;
    },

    _toggleFolderExpanded: function (libraryId, folderPath) {
        var k = libraryId + "|" + folderPath;
        if (this._expandedFolders[k]) {
            delete this._expandedFolders[k];
        } else {
            this._expandedFolders[k] = true;
        }
        try {
            window.localStorage.setItem("icps.expandedFolders", JSON.stringify(this._expandedFolders));
        } catch (e) {}
        this._refreshGrid();
    },

    _updateStoreCount: function (albumKey, libraryId, count) {
        var idx = this.albumStore.findBy(function (r) {
            return r.get("key") === albumKey && r.get("library") === libraryId && r.get("type") !== "library_header";
        });
        if (idx >= 0) {
            this.albumStore.getAt(idx).set("photo_count", count);
            this.albumStore.getAt(idx).commit();
        }
    },

    _folderPath: function (record) {
        if (record.get("key")) return record.get("key");
        var parent = record.get("parent_folder") || "";
        return parent ? parent + "/" + record.get("name") : record.get("name");
    },

    // Albums anywhere below a folder, including sub-folders. Works on the
    // tree data, not the store — collapsed rows are not in the store.
    _folderAlbums: function (folderPath, libraryId) {
        var albums = this._getLibraryAlbums(libraryId);
        var prefix = folderPath + "/";
        var result = [];
        for (var i = 0; i < albums.length; i++) {
            var parent = albums[i].parent_folder || "";
            if (albums[i].type !== "folder" &&
                (parent === folderPath || parent.indexOf(prefix) === 0)) {
                result.push(albums[i]);
            }
        }
        return result;
    },

    _toggleFolderSync: function (folderPath, libraryId) {
        var state = this._getFolderCheckState(folderPath, libraryId);
        var newVal = state !== "all";
        var albums = this._folderAlbums(folderPath, libraryId);
        for (var i = 0; i < albums.length; i++) {
            var key = albums[i].key || albums[i].name;
            if (this._isAlbumSyncEnabled(key, libraryId) === newVal) continue;
            this._setAlbumSyncEnabled(key, libraryId, newVal);
            this._toggleAlbumSync(key, newVal, albums[i].type, libraryId);
        }
        this._refreshGrid();
    },

    _refreshFolderCheckboxes: function (folderPath, libraryId) {
        if (!folderPath) return;
        var self = this;
        var view = this.albumListView.getView();
        if (!view) return;
        var idx = this.albumStore.findBy(function (r) {
            return r.get("type") === "folder" && r.get("library") === libraryId
                && self._folderPath(r) === folderPath;
        });
        if (idx >= 0) view.refreshRow(idx);
        var slash = folderPath.lastIndexOf("/");
        if (slash > 0) {
            this._refreshFolderCheckboxes(folderPath.substring(0, slash), libraryId);
        }
    },

    _getFolderCheckState: function (folderPath, libraryId) {
        var albums = this._folderAlbums(folderPath, libraryId);
        var total = albums.length, enabled = 0;
        for (var i = 0; i < albums.length; i++) {
            if (this._isAlbumSyncEnabled(albums[i].key || albums[i].name, libraryId)) enabled++;
        }
        if (total === 0 || enabled === 0) return "none";
        if (enabled === total) return "all";
        return "some";
    },

    // ── Sync state helpers ──────────────────────────────────────────

    _isAlbumSyncEnabled: function (albumName, libraryId) {
        var cfg = this.syncConfig;
        if (libraryId === "shared") {
            var slSel = (cfg.shared_library && cfg.shared_library.selected) || {};
            // Backend syncs the shared "All Photos" until explicitly unticked
            if (albumName === "All Photos" && !(albumName in slSel)) return true;
            return !!slSel[albumName];
        }
        if (libraryId === "shared_albums") {
            return !!(cfg.shared_albums && cfg.shared_albums.selected || {})[albumName];
        }
        return !!((cfg.albums && cfg.albums.selected || {})[albumName]);
    },

    _setAlbumSyncEnabled: function (albumName, libraryId, enabled) {
        var cfg = this.syncConfig;
        if (libraryId === "shared") {
            if (!cfg.shared_library) cfg.shared_library = {};
            if (!cfg.shared_library.selected) cfg.shared_library.selected = {};
            cfg.shared_library.selected[albumName] = enabled;
        } else if (libraryId === "shared_albums") {
            if (!cfg.shared_albums) cfg.shared_albums = {};
            if (!cfg.shared_albums.selected) cfg.shared_albums.selected = {};
            cfg.shared_albums.selected[albumName] = enabled;
        } else {
            if (!cfg.albums) cfg.albums = {};
            if (!cfg.albums.selected) cfg.albums.selected = {};
            cfg.albums.selected[albumName] = enabled;
        }
    },

    _getLibraryAlbums: function (libraryId) {
        var libs = this._treeData.libraries || [];
        for (var i = 0; i < libs.length; i++) {
            if (libs[i].id === libraryId) return libs[i].albums || [];
        }
        return [];
    },

    _toggleAlbumSync: function (albumName, enabled, albumType, libraryId) {
        if (!this.currentAccountId) return;
        var self = this;
        var reqParams = {
            action: "set_album",
            account_id: this.currentAccountId,
            album: albumName,
            enabled: enabled ? "true" : "false"
        };
        if (albumType === "shared") reqParams.album_type = "shared";
        if (libraryId && libraryId !== "personal") reqParams.library = libraryId;
        this.appWin.apiRequest("config", reqParams, function (success, data, errMsg) {
            if (!success) {
                self._setAlbumSyncEnabled(albumName, libraryId, !enabled);
                self._refreshGrid();
                SYNO.SDS.iCloudSync._showMsg(
                    SYNO.SDS.iCloudSync._T("album:error_title"),
                    Ext.util.Format.htmlEncode(errMsg || SYNO.SDS.iCloudSync._T("album:error_save_failed")),
                    "info"
                );
            }
        });
    },

    _applySyncConfig: function () {
        this._refreshGrid();
    },

    loadAlbums: function (accountId) {
        var self = this;
        this.currentAccountId = accountId;
        this.albumStore.removeAll();
        this._treeData = { libraries: [] };
        this._refreshGrid();
        this.showProgress();

        // Load sync config for this account
        this.appWin.apiRequest("config", {
            action: "get",
            account_id: accountId
        }, function (success, data) {
            if (success && data) {
                self.syncConfig = data;
            }
        });

        // Step 1: Try loading from local cache first (instant, no Apple API)
        this.appWin.apiRequest("album", {
            action: "cached",
            account_id: accountId
        }, function (success, data) {
            if (success && data.libraries && data.libraries.length > 0) {
                self._treeData = { libraries: data.libraries };
                self._applySyncConfig();
                self.hideProgress();
                var totalAlbums = (data.albums || []).length;
                self.photoPanel.body.update(
                    '<div style="text-align: center; padding: 40px; color: #999;">' +
                    SYNO.SDS.iCloudSync._T("album:empty_count", [totalAlbums]) +
                    '</div>'
                );
            }

            // Step 2: Refresh from Apple API in background
            self._refreshFromApi(accountId);
        });
    },

    _refreshFromApi: function (accountId) {
        var self = this;
        var hadCache = (this._treeData.libraries || []).length > 0;
        if (!hadCache) self.showProgress();

        this.appWin.apiRequest("album", {
            action: "list",
            account_id: accountId
        }, function (success, data, errMsg, errObj) {

            if (success && data.libraries) {
                self._treeData = { libraries: data.libraries };
                self._applySyncConfig();
                if (data.selection_migrated) {
                    // Server moved name-keyed selections to path keys (#81)
                    self.appWin.apiRequest("config", {
                        action: "get",
                        account_id: accountId
                    }, function (ok, cfg) {
                        if (ok && cfg) {
                            self.syncConfig = cfg;
                            self._applySyncConfig();
                        }
                    });
                }
                if (!hadCache) {
                    var totalAlbums = (data.albums || []).length;
                    self.photoPanel.body.update(
                        '<div style="text-align: center; padding: 40px; color: #999;">' +
                        SYNO.SDS.iCloudSync._T("album:empty_count", [totalAlbums]) +
                        '</div>'
                    );
                }
                // Refresh counts in background
                self._loadAlbumCounts(data.albums || [], 0);
            } else {
                self.hideProgress();
                var isADP = errObj && errObj.code === 320;
                var html;
                if (isADP) {
                    html = '<div style="text-align: center; padding: 40px;">' +
                        '<div style="display: inline-block; max-width: 520px; text-align: left; background: #fff3cd; border: 1px solid #ffc107; border-radius: 6px; padding: 16px 20px;">' +
                        '<div style="font-weight: bold; font-size: 14px; margin-bottom: 8px; color: #856404;">' +
                        Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("album:adp_title")) +
                        '</div>' +
                        '<div style="font-size: 13px; color: #856404; line-height: 1.5;">' +
                        Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("album:adp_message")) +
                        '</div></div></div>';
                } else {
                    // Also when a cached tree is shown — otherwise a failed
                    // refresh left an incomplete cached list with no hint (#81).
                    var msg = SYNO.SDS.iCloudSync._T("album:error_load_failed");
                    if (errMsg) msg += ": " + errMsg;
                    html = '<div style="text-align: center; padding: 40px; color: #c00;">' +
                        Ext.util.Format.htmlEncode(msg) +
                        '</div>';
                }
                if (html) {
                    self.photoPanel.body.update(html);
                }
            }
        // Listing walks every folder level on Apple's side; libraries with
        // hundreds of nested albums need more than a minute (#81).
        }, 600000);
    },

    _loadAlbumCounts: function (albums, index) {
        var self = this;
        // Build a flat list of all albums with their library context
        if (!this._countQueue) {
            this._countQueue = [];
            var libs = this._treeData.libraries || [];
            for (var li = 0; li < libs.length; li++) {
                var libAlbums = libs[li].albums || [];
                for (var ai = 0; ai < libAlbums.length; ai++) {
                    if (libAlbums[ai].type !== "folder") {
                        this._countQueue.push({ name: libAlbums[ai].key || libAlbums[ai].name, library: libs[li].id, _ref: libAlbums[ai] });
                    }
                }
            }
        }
        if (index >= this._countQueue.length) {
            this.hideProgress();
            this._countQueue = null;
            return;
        }

        var item = this._countQueue[index];
        var reqParams = {
            action: "count",
            account_id: this.currentAccountId,
            album: item.name
        };
        if (item.library && item.library !== "personal") reqParams.library = item.library;
        this.appWin.apiRequest("album", reqParams, function (success, data) {
            if (success && data.photo_count !== undefined) {
                item._ref.photo_count = data.photo_count;
                self._updateStoreCount(item.name, item.library, data.photo_count);
            }
            self._loadAlbumCounts(albums, index + 1);
        });
    },

    // Page size for lazy-load. Sticks to the same batch CloudKit tends to
    // return (~100 pair cap) so we rarely get partial pages.
    PAGE_SIZE: 100,

    _thumbSizePx: function () {
        return (this.photoSizeSlider && this.photoSizeSlider.getValue()) || 120;
    },

    _applyThumbSize: function (px) {
        // Re-size existing thumbnails in place; new ones picked up on next append.
        var grid = this.photoPanel.body.dom.querySelector(".ics-thumb-grid");
        if (!grid) return;
        var h = Math.round(px * 0.75);
        var tiles = grid.querySelectorAll(".ics-thumb-tile");
        for (var i = 0; i < tiles.length; i++) {
            tiles[i].style.width = px + "px";
            var img = tiles[i].querySelector(".ics-thumb-img");
            if (img) { img.style.width = px + "px"; img.style.height = h + "px"; }
            var ph = tiles[i].querySelector(".ics-thumb-ph");
            if (ph) { ph.style.width = px + "px"; ph.style.height = h + "px"; }
        }
    },

    _renderThumb: function (photo, px, idx) {
        var proxyBase = SYNO.SDS.iCloudSync.apiUrl("method=thumb") + "&url=";
        var thumbUrl = photo.thumb_url ? proxyBase + encodeURIComponent(photo.thumb_url) : "";
        var title = Ext.util.Format.htmlEncode(photo.filename || "");
        var sizeKB = photo.size ? Math.round(photo.size / 1024) : 0;
        var dims = (photo.width && photo.height) ? photo.width + "\u00d7" + photo.height : "";
        var tooltip = title + (dims ? " (" + dims + ")" : "") + (sizeKB ? " " + sizeKB + " KB" : "");
        var h = Math.round(px * 0.75);
        var selected = this._cart && photo.id && this._cart[photo.id];
        var borderColor = selected ? "#057feb" : "#e0e0e0";
        var checkBg = selected ? "#057feb" : "rgba(255,255,255,0.85)";
        var checkColor = selected ? "#fff" : "transparent";

        var html = '<div class="ics-thumb-tile' + (selected ? ' ics-selected' : '') + '" data-idx="' + idx + '" style="position:relative;width:' + px + 'px;text-align:center;background:#fff;border:2px solid ' + borderColor + ';border-radius:4px;overflow:hidden;cursor:pointer;" title="' + tooltip + '">';
        if (thumbUrl) {
            html += '<img class="ics-thumb-img" src="' + thumbUrl + '" style="width:' + px + 'px;height:' + h + 'px;object-fit:cover;display:block;" onerror="this.style.display=\'none\'" />';
        } else {
            html += '<div class="ics-thumb-ph" style="width:' + px + 'px;height:' + h + 'px;background:#eee;display:flex;align-items:center;justify-content:center;color:#aaa;font-size:24px;">' +
                    (photo.is_video ? '\u25b6' : '\ud83d\uddbc') + '</div>';
        }
        html += '<div class="ics-thumb-check" data-action="select" style="position:absolute;top:6px;left:6px;width:22px;height:22px;border-radius:11px;background:' + checkBg + ';border:1px solid #888;color:' + checkColor + ';display:flex;align-items:center;justify-content:center;font-size:14px;font-weight:bold;line-height:1;cursor:pointer;user-select:none;">\u2713</div>';
        html += '<div style="padding:4px;font-size:10px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#555;">' + title + '</div>';
        html += '</div>';
        return html;
    },

    _toggleSelect: function (idx) {
        var v = this._photoView;
        if (!v) return;
        var p = v.photos[idx];
        if (!p || !p.id) return;
        if (this._cart[p.id]) {
            delete this._cart[p.id];
        } else {
            this._cart[p.id] = {
                id: p.id,
                url: p.original_url || p.medium_url,
                filename: p.filename || ("photo_" + p.id + ".jpg"),
                thumb_url: p.thumb_url,
                album: v.album,
                width: p.width,
                height: p.height,
                size: p.size,
                is_video: p.is_video
            };
        }
        this._refreshTileSelection(idx);
        this._updateCartToolbar();
    },

    _refreshTileSelection: function (idx) {
        var v = this._photoView;
        if (!v) return;
        var tile = this.photoPanel.body.dom.querySelector('.ics-thumb-tile[data-idx="' + idx + '"]');
        if (!tile) return;
        var p = v.photos[idx];
        var sel = p && p.id && this._cart[p.id];
        tile.style.borderColor = sel ? "#057feb" : "#e0e0e0";
        var chk = tile.querySelector(".ics-thumb-check");
        if (chk) {
            chk.style.background = sel ? "#057feb" : "rgba(255,255,255,0.85)";
            chk.style.color = sel ? "#fff" : "transparent";
        }
    },

    _updateCartToolbar: function () {
        var n = Object.keys(this._cart || {}).length;
        if (this.cartBtn) {
            this.cartBtn.setText(n > 0
                ? SYNO.SDS.iCloudSync._T("album:btn_cart", [n])
                : SYNO.SDS.iCloudSync._T("album:btn_cart_empty"));
            this.cartBtn.setDisabled(n === 0);
        }
        if (this.clearCartBtn) this.clearCartBtn.setDisabled(n === 0);
    },

    _refreshAllTiles: function () {
        var tiles = this.photoPanel.body.dom.querySelectorAll(".ics-thumb-tile");
        for (var i = 0; i < tiles.length; i++) {
            var idx = parseInt(tiles[i].getAttribute("data-idx"), 10);
            if (!isNaN(idx)) this._refreshTileSelection(idx);
        }
    },

    _removeFromCart: function (id) {
        if (this._cart[id]) {
            delete this._cart[id];
            this._refreshAllTiles();
            this._updateCartToolbar();
        }
    },

    _clearCart: function () {
        this._cart = {};
        this._refreshAllTiles();
        this._updateCartToolbar();
    },

    _triggerBrowserDownload: function (url) {
        var a = document.createElement("a");
        a.href = url;
        a.style.display = "none";
        document.body.appendChild(a);
        a.click();
        setTimeout(function () { document.body.removeChild(a); }, 1000);
    },

    _downloadPhoto: function (photo) {
        var url = photo.original_url || photo.medium_url || photo.url;
        if (!url) return;
        var q = SYNO.SDS.iCloudSync.apiUrl("method=download") +
                "&url=" + encodeURIComponent(url) +
                "&filename=" + encodeURIComponent(photo.filename || "photo.jpg");
        this._triggerBrowserDownload(q);
    },

    _exportCart: function (onDone) {
        var ids = Object.keys(this._cart || {});
        if (!ids.length) return;
        var items = [];
        for (var i = 0; i < ids.length; i++) {
            var e = this._cart[ids[i]];
            if (!e || !e.url) continue;
            items.push({ url: e.url, filename: e.filename });
        }
        if (!items.length) return;

        var zipname = "iCloud_export.zip";
        var self = this;

        fetch(SYNO.SDS.iCloudSync.apiUrl("method=download_zip"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ items: items, zipname: zipname })
        }).then(function (r) {
            if (!r.ok) throw new Error("HTTP " + r.status);
            var failedHeader = r.headers.get("X-Export-Failed") || "";
            return r.blob().then(function (blob) {
                return { blob: blob, failed: failedHeader };
            });
        }).then(function (res) {
            var url = URL.createObjectURL(res.blob);
            var a = document.createElement("a");
            a.href = url;
            a.download = zipname;
            document.body.appendChild(a);
            a.click();
            setTimeout(function () {
                document.body.removeChild(a);
                URL.revokeObjectURL(url);
            }, 1000);
            if (res.failed) {
                var n = res.failed.split(",").filter(Boolean).length;
                if (n > 0) {
                    SYNO.SDS.iCloudSync._showDialog({
                        level: "error",
                        title: SYNO.SDS.iCloudSync._T("common:error"),
                        msg: SYNO.SDS.iCloudSync._T("album:export_partial", [n])
                    });
                }
            }
            if (onDone) onDone(true);
        }).catch(function (e) {
            SYNO.SDS.iCloudSync._showDialog({
                level: "error",
                title: SYNO.SDS.iCloudSync._T("common:error"),
                msg: SYNO.SDS.iCloudSync._T("album:export_failed") + " " + (e.message || "")
            });
            if (onDone) onDone(false);
        });
    },

    _openCart: function () {
        var self = this;
        var proxyBase = SYNO.SDS.iCloudSync.apiUrl("method=thumb") + "&url=";

        var buildHtml = function () {
            var ids = Object.keys(self._cart || {});
            if (!ids.length) {
                return '<div style="padding:40px;text-align:center;color:#888;">' +
                    Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("album:cart_empty")) +
                    '</div>';
            }
            var html = '<div class="ics-cart-grid" style="display:flex;flex-wrap:wrap;gap:10px;padding:10px;">';
            for (var i = 0; i < ids.length; i++) {
                var e = self._cart[ids[i]];
                var thumb = e.thumb_url ? proxyBase + encodeURIComponent(e.thumb_url) : "";
                var name = Ext.util.Format.htmlEncode(e.filename || "");
                var album = Ext.util.Format.htmlEncode(e.album || "");
                html += '<div class="ics-cart-tile" data-id="' + Ext.util.Format.htmlEncode(e.id) + '" style="width:160px;background:#fff;border:1px solid #e0e0e0;border-radius:4px;overflow:hidden;position:relative;">';
                if (thumb) {
                    html += '<img src="' + thumb + '" style="width:160px;height:120px;object-fit:cover;display:block;" />';
                } else {
                    html += '<div style="width:160px;height:120px;background:#eee;display:flex;align-items:center;justify-content:center;color:#aaa;font-size:24px;">' +
                            (e.is_video ? '\u25b6' : '\ud83d\uddbc') + '</div>';
                }
                html += '<div style="padding:6px 8px;font-size:11px;">' +
                        '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#333;" title="' + name + '">' + name + '</div>' +
                        '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#888;margin-top:2px;" title="' + album + '">' + album + '</div>' +
                        '</div>';
                html += '<div style="display:flex;border-top:1px solid #eee;">' +
                        '<div data-action="dl" style="flex:1;text-align:center;padding:6px 0;cursor:pointer;color:#057feb;font-size:11px;border-right:1px solid #eee;" title="' +
                          Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("album:btn_save")) + '">\u2b73</div>' +
                        '<div data-action="rm" style="flex:1;text-align:center;padding:6px 0;cursor:pointer;color:#d9534f;font-size:11px;" title="' +
                          Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("common:delete")) + '">\u2715</div>' +
                        '</div>';
                html += '</div>';
            }
            html += '</div>';
            return html;
        };

        var panel = new Ext.Panel({
            autoScroll: true,
            border: false,
            bodyStyle: "background:#fafafa;",
            html: buildHtml()
        });

        var refresh = function () {
            panel.body.update(buildHtml());
            bindClicks();
            self._updateCartToolbar();
            footerCount.setText(SYNO.SDS.iCloudSync._T("album:cart_count", [Object.keys(self._cart).length]));
            exportBtn.setDisabled(Object.keys(self._cart).length === 0);
            clearBtn.setDisabled(Object.keys(self._cart).length === 0);
        };

        var bindClicks = function () {
            var root = panel.body.dom;
            root.onclick = function (e) {
                var target = e.target.closest ? e.target.closest("[data-action]") : null;
                if (!target) return;
                var tile = target.closest(".ics-cart-tile");
                if (!tile) return;
                var id = tile.getAttribute("data-id");
                var entry = self._cart[id];
                if (!entry) return;
                var action = target.getAttribute("data-action");
                if (action === "rm") {
                    self._removeFromCart(id);
                    refresh();
                } else if (action === "dl") {
                    self._downloadPhoto(entry);
                }
            };
        };

        var exportBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("album:btn_export_all"),
            btnStyle: "blue",
            disabled: Object.keys(self._cart).length === 0,
            handler: function () {
                exportBtn.setDisabled(true);
                var orig = exportBtn.getText();
                exportBtn.setText(SYNO.SDS.iCloudSync._T("album:exporting"));
                self._exportCart(function () {
                    exportBtn.setText(orig);
                    exportBtn.setDisabled(Object.keys(self._cart).length === 0);
                });
            }
        });
        var clearBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("album:btn_clear_cart"),
            disabled: Object.keys(self._cart).length === 0,
            handler: function () {
                self._clearCart();
                refresh();
            }
        });
        var closeBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("common:close"),
            handler: function () { win.close(); }
        });
        var footerCount = new Ext.Toolbar.TextItem({
            text: SYNO.SDS.iCloudSync._T("album:cart_count", [Object.keys(self._cart).length])
        });

        var WinCls = (SYNO.SDS && SYNO.SDS.ModalWindow) ? SYNO.SDS.ModalWindow : Ext.Window;
        var win = new WinCls({
            title: SYNO.SDS.iCloudSync._T("album:cart_title"),
            icon: "/webman/3rdparty/iCloudSync/images/gallery_16.png",
            modal: true,
            width: Math.min(Ext.getBody().getWidth() - 100, 900),
            height: Math.min(Ext.getBody().getHeight() - 100, 700),
            resizable: true,
            maximizable: true,
            layout: "fit",
            items: [panel],
            fbar: {
                items: [footerCount, "->", clearBtn, exportBtn, closeBtn]
            },
            listeners: {
                afterrender: function () { bindClicks(); }
            }
        });
        win.show();
    },

    loadPhotos: function (albumName, libraryId) {
        var self = this;
        if (!this.currentAccountId) return;
        libraryId = libraryId || "personal";

        // Find album metadata for lazy-load strategy.
        var idx = this.albumStore.findBy(function (r) {
            return r.get("key") === albumName && r.get("library") === libraryId && r.get("type") !== "library_header";
        });
        var rec = idx >= 0 ? this.albumStore.getAt(idx) : null;
        var albumType = rec ? rec.get("type") : "user";
        var albumTotal = rec ? (rec.get("photo_count") || 0) : 0;

        var direction = this.photoSortCombo ? this.photoSortCombo.getValue() : "DESCENDING";

        // CloudKit DESCENDING starts rank 0 at newest and N-1 at oldest, so
        // paginating N-1→0 renders oldest-first. Emulate newest-first by
        // fetching ASC from near the end and reversing client-side.
        // Only use reverse-trick if we have a known positive total.
        var useReverseTrick = (direction === "DESCENDING" && albumTotal > 0);

        var initialOffset;
        var windowStart = 0, windowEnd = 0;
        if (useReverseTrick) {
            windowEnd = albumTotal;
            windowStart = Math.max(albumTotal - this.PAGE_SIZE, 0);
            initialOffset = windowStart;
        } else {
            initialOffset = 0;
        }

        this._photoViewGen++;
        this._photoView = {
            gen: this._photoViewGen,
            album: albumName,
            libraryId: libraryId,
            albumType: albumType,
            total: albumTotal,
            direction: direction,
            useReverseTrick: useReverseTrick,
            offset: initialOffset,
            windowStart: windowStart,
            windowEnd: windowEnd,
            windowBuffer: [],
            loaded: 0,
            loading: false,
            done: false,
            photos: []  // flat ordered list, used for preview prev/next
        };

        // Reset body to a fresh grid shell.
        this.photoPanel.body.update(
            '<div class="ics-thumb-grid" style="display:flex;flex-wrap:wrap;gap:6px;"></div>' +
            '<div class="ics-thumb-footer" style="text-align:center;padding:12px;color:#888;font-size:12px;">' +
              Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("album:loading_photos")) +
            '</div>'
        );

        // Bind scroll + dblclick listeners once per panel.
        if (!this._scrollBound) {
            this._scrollBound = true;
            var bodyEl = this.photoPanel.body.dom;
            bodyEl.addEventListener("scroll", function () {
                var v = self._photoView;
                if (!v || v.loading || v.done) return;
                var nearBottom = (bodyEl.scrollTop + bodyEl.clientHeight) >= (bodyEl.scrollHeight - 300);
                if (nearBottom) self._fetchNextPage();
            });
            bodyEl.addEventListener("dblclick", function (e) {
                var tile = e.target.closest ? e.target.closest(".ics-thumb-tile") : null;
                if (!tile) return;
                var idx = parseInt(tile.getAttribute("data-idx"), 10);
                if (!isNaN(idx)) self._openPreview(idx);
            });
            bodyEl.addEventListener("click", function (e) {
                var check = e.target.closest ? e.target.closest('.ics-thumb-check[data-action="select"]') : null;
                if (!check) return;
                var tile = check.closest(".ics-thumb-tile");
                if (!tile) return;
                e.stopPropagation();
                e.preventDefault();
                var idx = parseInt(tile.getAttribute("data-idx"), 10);
                if (!isNaN(idx)) self._toggleSelect(idx);
            });
        }

        this._fetchNextPage();
    },

    _openPreview: function (idx) {
        var self = this;
        var v = this._photoView;
        if (!v || !v.photos || !v.photos.length) return;
        if (idx < 0 || idx >= v.photos.length) return;

        var proxyBase = SYNO.SDS.iCloudSync.apiUrl("method=thumb") + "&url=";
        var state = { idx: idx };

        var imgEl, captionEl, counterEl;

        var render = function () {
            var p = v.photos[state.idx];
            var url = p.medium_url || p.thumb_url || "";
            imgEl.src = url ? proxyBase + encodeURIComponent(url) : "";
            var dims = (p.width && p.height) ? p.width + "\u00d7" + p.height : "";
            var sizeKB = p.size ? Math.round(p.size / 1024) : 0;
            var sizeTxt = sizeKB > 1024 ? (sizeKB / 1024).toFixed(1) + " MB" : sizeKB + " KB";
            captionEl.innerHTML = Ext.util.Format.htmlEncode(p.filename || "") +
                (dims ? '  \u2014  ' + dims : '') +
                (sizeKB ? '  \u2014  ' + sizeTxt : '');
            counterEl.innerHTML = (state.idx + 1) + " / " + v.photos.length;
        };

        var go = function (delta) {
            var next = state.idx + delta;
            if (next < 0) next = v.photos.length - 1;
            if (next >= v.photos.length) next = 0;
            state.idx = next;
            render();
        };

        var saveLabel = Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("album:btn_save"));
        var html =
            '<div style="position:relative;display:flex;flex-direction:column;height:100%;background:#1e1e1e;">' +
              '<div style="flex:1;display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative;">' +
                '<img class="ics-preview-img" style="max-width:100%;max-height:100%;object-fit:contain;display:block;" />' +
                '<div class="ics-preview-prev" style="position:absolute;left:10px;top:50%;transform:translateY(-50%);width:44px;height:44px;border-radius:22px;background:rgba(0,0,0,0.5);color:#fff;display:flex;align-items:center;justify-content:center;cursor:pointer;font-size:24px;user-select:none;">\u2039</div>' +
                '<div class="ics-preview-next" style="position:absolute;right:10px;top:50%;transform:translateY(-50%);width:44px;height:44px;border-radius:22px;background:rgba(0,0,0,0.5);color:#fff;display:flex;align-items:center;justify-content:center;cursor:pointer;font-size:24px;user-select:none;">\u203a</div>' +
                '<div class="ics-preview-counter" style="position:absolute;top:10px;right:14px;color:#fff;background:rgba(0,0,0,0.5);padding:4px 10px;border-radius:12px;font-size:12px;"></div>' +
              '</div>' +
              '<div style="display:flex;align-items:center;gap:10px;padding:8px 14px;background:#111;border-top:1px solid #000;">' +
                '<div class="ics-preview-caption" style="flex:1;color:#eee;font-size:12px;text-align:center;"></div>' +
                '<button type="button" class="ics-preview-save" style="background:#057feb;color:#fff;border:0;border-radius:4px;padding:6px 14px;font-size:12px;cursor:pointer;">\u2b73 ' + saveLabel + '</button>' +
              '</div>' +
            '</div>';

        var WinClass = (SYNO.SDS && SYNO.SDS.ModalWindow) ? SYNO.SDS.ModalWindow : Ext.Window;
        var win = new WinClass({
            title: SYNO.SDS.iCloudSync._T("album:preview_title"),
            modal: true,
            width: Math.min(Ext.getBody().getWidth() - 80, 1200),
            height: Math.min(Ext.getBody().getHeight() - 80, 900),
            layout: "fit",
            resizable: true,
            maximizable: true,
            closable: true,
            closeAction: "close",
            html: html,
            listeners: {
                afterrender: function (w) {
                    var dom = w.body.dom;
                    imgEl = dom.querySelector(".ics-preview-img");
                    captionEl = dom.querySelector(".ics-preview-caption");
                    counterEl = dom.querySelector(".ics-preview-counter");
                    dom.querySelector(".ics-preview-prev").addEventListener("click", function () { go(-1); });
                    dom.querySelector(".ics-preview-next").addEventListener("click", function () { go(1); });
                    var saveBtn = dom.querySelector(".ics-preview-save");
                    if (saveBtn) saveBtn.addEventListener("click", function () {
                        self._downloadPhoto(v.photos[state.idx]);
                    });
                    render();

                    var keyHandler = function (e) {
                        if (e.keyCode === 37) { go(-1); e.preventDefault(); }
                        else if (e.keyCode === 39) { go(1); e.preventDefault(); }
                        else if (e.keyCode === 27) { w.close(); }
                    };
                    document.addEventListener("keydown", keyHandler);
                    w.on("close", function () {
                        document.removeEventListener("keydown", keyHandler);
                    });
                }
            }
        });
        win.show();
    },

    _fetchNextPage: function () {
        var self = this;
        var v = this._photoView;
        if (!v || v.loading || v.done) return;
        v.loading = true;
        var gen = v.gen;

        // Decide the API direction. For the reverse-trick path we always
        // fetch ASC and flip client-side.
        var apiDirection = v.useReverseTrick ? "ASCENDING" : v.direction;
        var requestedLimit = this.PAGE_SIZE;

        // For reverse-trick, cap the limit to the remaining records in the
        // current window — we walk one [windowStart, windowEnd) window at a
        // time, retrying at the same offset if CloudKit returns a partial batch.
        if (v.useReverseTrick) {
            requestedLimit = Math.min(this.PAGE_SIZE, Math.max(v.windowEnd - v.offset, 3));
        }

        var reqParams = {
            action: "photos",
            account_id: this.currentAccountId,
            album: v.album,
            limit: requestedLimit,
            offset: v.offset,
            direction: apiDirection
        };
        if (v.libraryId && v.libraryId !== "personal") reqParams.library = v.libraryId;
        this.appWin.apiRequest("album", reqParams, function (success, data, errMsg) {
            v.loading = false;
            if (gen !== self._photoViewGen) return;
            var footer = self.photoPanel.body.dom.querySelector(".ics-thumb-footer");

            if (!success) {
                if (footer) footer.innerHTML = '<span style="color:#c00;">' +
                    Ext.util.Format.htmlEncode(errMsg || SYNO.SDS.iCloudSync._T("overview:status_error")) + '</span>';
                v.done = true;
                return;
            }

            var photos = (data && data.photos) || [];
            if (data && typeof data.total === "number" && data.total > 0) {
                if (v.total <= 0 || data.total > v.total) {
                    v.total = data.total;
                    if (v.useReverseTrick && v.windowEnd < v.total) {
                        v.windowEnd = v.total;
                    }
                }
            }

            var renderBatch = photos;  // photos to append to grid right now

            if (v.useReverseTrick) {
                // Accumulate into current window's buffer. Advance offset by
                // actual photos.length so partial batches are retried at the
                // correct offset instead of jumping past a gap.
                if (photos.length > 0) {
                    v.windowBuffer = v.windowBuffer.concat(photos);
                    v.offset += photos.length;
                }

                var windowFull = (v.offset >= v.windowEnd);
                var windowStalled = (photos.length === 0);

                if (windowFull || windowStalled) {
                    // Flush window to grid in reverse order (newest first).
                    renderBatch = v.windowBuffer.slice().reverse();
                    v.windowBuffer = [];

                    if (v.windowStart === 0) {
                        v.done = true;
                    } else {
                        v.windowEnd = v.windowStart;
                        v.windowStart = Math.max(v.windowStart - self.PAGE_SIZE, 0);
                        v.offset = v.windowStart;
                    }
                } else {
                    // Window not yet complete — don't render yet, fetch more at new offset.
                    renderBatch = [];
                }
            }

            // Append to grid.
            var grid = self.photoPanel.body.dom.querySelector(".ics-thumb-grid");
            if (grid && renderBatch.length > 0) {
                var px = self._thumbSizePx();
                var chunk = "";
                var startIdx = v.photos.length;
                for (var i = 0; i < renderBatch.length; i++) {
                    v.photos.push(renderBatch[i]);
                    chunk += self._renderThumb(renderBatch[i], px, startIdx + i);
                }
                grid.insertAdjacentHTML("beforeend", chunk);
            }
            v.loaded += renderBatch.length;

            // Advance offset / done-flag for non-reverse-trick paths.
            if (!v.useReverseTrick) {
                if (photos.length === 0) {
                    v.done = true;
                } else if (apiDirection === "ASCENDING") {
                    v.offset += photos.length;
                    if (v.total > 0 && v.offset >= v.total) v.done = true;
                } else { // DESCENDING (photostream/smart)
                    v.offset -= photos.length;
                    if (v.offset < 0) v.done = true;
                }
            }

            if (v.done && v.loaded === 0) {
                self.photoPanel.body.update(
                    '<div style="text-align: center; padding: 40px; color: #999;">' + SYNO.SDS.iCloudSync._T("album:empty_photos") + '</div>'
                );
                return;
            }

            if (footer) {
                if (v.done) {
                    footer.innerHTML = SYNO.SDS.iCloudSync._T("album:footer_photos_shown", [v.loaded.toLocaleString("de-DE")]);
                } else {
                    footer.innerHTML = SYNO.SDS.iCloudSync._T("album:footer_loading_count", [v.loaded.toLocaleString("de-DE"), v.total ? v.total.toLocaleString("de-DE") : "?"]);
                }
            }

            // If the content doesn't yet fill the panel, immediately pull
            // another page so lazy-load works even when the viewport is big.
            var bodyEl = self.photoPanel.body.dom;
            var midWindow = v.useReverseTrick && v.windowBuffer.length > 0;
            var nothingRendered = renderBatch.length === 0;
            var viewportEmpty = bodyEl.scrollHeight <= bodyEl.clientHeight + 50;
            if (!v.done && (midWindow || nothingRendered || viewportEmpty)) {
                // setTimeout so DOM reflow completes before deciding to refetch.
                setTimeout(function () {
                    if (!v.done && !v.loading) self._fetchNextPage();
                }, 0);
            }
        });
    }
});

// --- Sync Settings ---
// One class, two tabs: part "folder" holds what only matters for the folder
// target, part "general" what applies to the account whatever the target.
// Each part saves only its own fields; the backend merges them.
Ext.define("SYNO.SDS.iCloudSync.SyncSettings", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this;
        this.currentAccountId = null;
        this.part = config.part || "folder";
        var isFolder = this.part === "folder";

        var folderOptions = [
            ["year_month_day", SYNO.SDS.iCloudSync._T("settings:folder_year_month_day")],
            ["year_month", SYNO.SDS.iCloudSync._T("settings:folder_year_month")],
            ["year", SYNO.SDS.iCloudSync._T("settings:folder_year")],
            ["flat", SYNO.SDS.iCloudSync._T("settings:folder_flat")]
        ];

        // Target directory — text field + browse button
        this.targetDirField = new SYNO.ux.TextFilter({
            fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_target_dir"),
            name: "target_dir",
            value: "",
            emptyText: SYNO.SDS.iCloudSync._T("settings:placeholder_target_dir"),
            flex: 1
        });

        this.browseBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("settings:btn_browse"),
            margins: "0 0 0 8",  // hbox margin: counted in the width, unlike a CSS margin
            handler: function () { self._openFolderChooser(); }
        });

        this.targetDirComposite = new Ext.Container({
            fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_target_dir"),
            // Room for the field border and the button: at exactly 28 px the
            // hbox (overflow hidden) cut off their bottom and right edges
            layout: "hbox",
            layoutConfig: { align: "middle" },
            height: 32,
            anchor: "-4",
            items: [this.targetDirField, this.browseBtn]
        });

        this.saveBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("common:save"),
            btnStyle: "blue",
            handler: function () { self.saveConfig(); }
        });

        // Inline banner shown while a sync is running. Setting changes are
        // rejected by the backend during a sync, so we surface that here
        // instead of letting the user click Save and get a popup error.
        this.syncBlockedBanner = new Ext.BoxComponent({
            hidden: true,
            autoEl: {
                tag: "div",
                cls: "ics-sync-block-banner",
                style: "background:#fff3cd;border-left:4px solid #f0ad4e;padding:10px 14px;margin:0 0 12px 0;font-size:13px;color:#7a5d00;",
                html: SYNO.SDS.iCloudSync._T("settings:banner_sync_blocked")
            }
        });

        // Folder part: shown while the Immich upload mode is on
        this.immichBanner = new Ext.BoxComponent({
            hidden: true,
            autoEl: {
                tag: "div",
                style: "background:#e8f2fd;border-left:4px solid #057feb;padding:10px 14px;margin:0 0 12px 0;font-size:13px;color:#1f4f7a;",
                html: SYNO.SDS.iCloudSync._T("settings:banner_immich_upload")
            }
        });

        this.settingsForm = new SYNO.ux.FormPanel({
            border: false,
            autoScroll: isFolder,
            autoHeight: !isFolder,
            bodyStyle: isFolder ? "padding: 20px; background: #fff;" : "padding: 20px 20px 0 20px; background: #fff;",
            labelWidth: 140,
            defaults: { anchor: "100%" },
            items: isFolder ? [
                this.syncBlockedBanner,
                this.immichBanner,
                { xtype: "syno_fieldset", title: SYNO.SDS.iCloudSync._T("settings:section_target"), items: [
                    this.targetDirComposite
                ]},
                { xtype: "syno_fieldset", title: SYNO.SDS.iCloudSync._T("settings:section_photostream"), items: [
                    { xtype: "syno_combobox", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_folder_structure"), name: "ps_folder",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: folderOptions }),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: "year_month", anchor: "100%" }
                ]},
                { xtype: "syno_fieldset", title: SYNO.SDS.iCloudSync._T("settings:section_albums"), items: [
                    { xtype: "syno_combobox", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_folder_structure"), name: "album_folder",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: folderOptions }),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: "flat", anchor: "100%" },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "album_dedup",
                      boxLabel: SYNO.SDS.iCloudSync._T("settings:checkbox_dedup"), checked: true }
                ]},
                { xtype: "syno_fieldset", title: SYNO.SDS.iCloudSync._T("settings:section_files"), items: [
                    { xtype: "syno_combobox", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_filenames"), name: "filenames",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["original", SYNO.SDS.iCloudSync._T("settings:filename_original")],
                          ["date_based", SYNO.SDS.iCloudSync._T("settings:filename_date_based")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: "original", anchor: "100%" },
                    { xtype: "syno_combobox", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_conflict"), name: "conflict",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["skip", SYNO.SDS.iCloudSync._T("settings:conflict_skip")],
                          ["overwrite", SYNO.SDS.iCloudSync._T("settings:conflict_overwrite")],
                          ["rename", SYNO.SDS.iCloudSync._T("settings:conflict_rename")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: "skip", anchor: "100%" },
                    { xtype: "syno_combobox", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_formats"), name: "formats",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["original", SYNO.SDS.iCloudSync._T("settings:format_original")],
                          ["jpg_only", SYNO.SDS.iCloudSync._T("settings:format_jpg_only")],
                          ["both", SYNO.SDS.iCloudSync._T("settings:format_both")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: "original", anchor: "100%",
                      listeners: {
                          select: function (combo, record) {
                              var slider = combo.ownerCt.find("name", "jpg_quality")[0];
                              if (slider) slider.setVisible(record.get("val") !== "original");
                          }
                      } },
                    { xtype: "syno_numberfield", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_jpg_quality"), name: "jpg_quality",
                      minValue: 10, maxValue: 100, value: 85, width: 80, hidden: true },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "format_folders",
                      boxLabel: SYNO.SDS.iCloudSync._T("settings:checkbox_format_folders") }
                ]}
            ] : [
                this.syncBlockedBanner,
                { xtype: "syno_fieldset", title: SYNO.SDS.iCloudSync._T("settings:section_general"), items: [
                    { xtype: "syno_combobox", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_sync_interval"), name: "sync_interval",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          [0, SYNO.SDS.iCloudSync._T("settings:interval_manual")],
                          [1, SYNO.SDS.iCloudSync._T("settings:interval_hourly")],
                          [3, SYNO.SDS.iCloudSync._T("settings:interval_3h")],
                          [6, SYNO.SDS.iCloudSync._T("settings:interval_6h")],
                          [12, SYNO.SDS.iCloudSync._T("settings:interval_12h")],
                          [24, SYNO.SDS.iCloudSync._T("settings:interval_daily")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: 6, anchor: "100%" },
                    { xtype: "syno_combobox", fieldLabel: SYNO.SDS.iCloudSync._T("settings:label_parallel_downloads"), name: "parallel_downloads",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          [1, SYNO.SDS.iCloudSync._T("settings:parallel_1")],
                          [2, "2"],
                          [4, SYNO.SDS.iCloudSync._T("settings:parallel_4")],
                          [6, "6"],
                          [8, SYNO.SDS.iCloudSync._T("settings:parallel_8")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: 4, anchor: "100%" },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "xmp_sidecars",
                      boxLabel: SYNO.SDS.iCloudSync._T("settings:checkbox_xmp_sidecars") },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "live_photos",
                      boxLabel: SYNO.SDS.iCloudSync._T("settings:checkbox_live_photos") },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "raw_pairs",
                      boxLabel: SYNO.SDS.iCloudSync._T("settings:checkbox_raw_pairs") },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "edited_photos",
                      boxLabel: SYNO.SDS.iCloudSync._T("settings:checkbox_edited_photos") }
                ]}
            ],
            fbar: isFolder ? { items: [this.saveBtn] } : undefined
        });

        var cfg = Ext.apply(isFolder ? {
            title: SYNO.SDS.iCloudSync._T("tab:folder"),
            layout: "fit",
            border: false,
            items: [this.settingsForm]
        } : {
            border: false,
            items: [this.settingsForm]
        }, config);
        delete cfg.part;

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    setSyncRunning: function (running) {
        if (this._syncRunning === running) return;
        this._syncRunning = running;
        if (this.syncBlockedBanner && this.syncBlockedBanner.setVisible) {
            this.syncBlockedBanner.setVisible(running);
        }
        if (this.saveBtn && this.saveBtn.setDisabled) {
            this.saveBtn.setDisabled(running);
        }
        if (this.browseBtn && this.browseBtn.setDisabled) {
            this.browseBtn.setDisabled(running);
        }
        // Disable every field in the form so the user can't tweak values
        // that would just be rejected on save.
        var form = this.settingsForm && this.settingsForm.getForm && this.settingsForm.getForm();
        if (form) {
            form.items.each(function (f) {
                if (f && f.setDisabled) f.setDisabled(running);
            });
        }
        this._lockFormatFields();
    },

    // Upload mode always stores and uploads the original file, so the
    // format options of the folder target have no effect then.
    setImmichMode: function (mode, keepLocal) {
        if (this.part !== "folder") return;
        this._immichUpload = mode === "upload";
        var txt = SYNO.SDS.iCloudSync._T(keepLocal === false
            ? "settings:banner_immich_upload_nocopy" : "settings:banner_immich_upload");
        if (this.immichBanner.el) this.immichBanner.el.update(txt);
        else this.immichBanner.autoEl.html = txt;  // not rendered yet
        this.immichBanner.setVisible(this._immichUpload);
        this._lockFormatFields();
        this.doLayout();
    },

    _lockFormatFields: function () {
        if (this.part !== "folder") return;
        var lock = !!(this._immichUpload || this._syncRunning);
        var self = this;
        ["formats", "jpg_quality", "format_folders"].forEach(function (n) {
            var f = self._field(n);
            if (f) f.setDisabled(lock);
        });
    },

    _openFolderChooser: function () {
        var self = this;
        try {
            var chooser = new SYNO.SDS.Utils.FileChooser.Chooser({
                owner: this.appWin,
                title: SYNO.SDS.iCloudSync._T("settings:chooser_title"),
                usage: { type: "chooseDir" },
                folderToolbar: true,
                listeners: {
                    choose: function (ch, path) {
                        // path object has .path property (e.g. "/photo/iCloud")
                        var p = (path && path.path) ? path.path : (typeof path === "string" ? path : "");
                        ch.close();
                        if (!p) return;
                        // Store the real path with volume prefix
                        SYNO.SDS.iCloudSync.realPath(p.charAt(0) === "/" ? p : "/" + p, function (real) {
                            self.targetDirField.setValue(real);
                            self._validateTargetPath(real);
                        });
                    }
                }
            });
            chooser.open();
        } catch (e) {
            // Fallback: if FileChooser is not available, let user type manually
            Ext.Msg.prompt(SYNO.SDS.iCloudSync._T("settings:prompt_title"), SYNO.SDS.iCloudSync._T("settings:prompt_instruction"), function (btn, text) {
                if (btn === "ok" && text) {
                    self.targetDirField.setValue(text);
                }
            }, this, false, this.targetDirField.getValue());
        }
    },

    _getDsmUser: function () {
        try { var u = _S("user"); if (u) return u; } catch (e) {}
        try { var u2 = SYNO.SDS.UserSettings && SYNO.SDS.UserSettings.getUser && SYNO.SDS.UserSettings.getUser(); if (u2) return typeof u2 === "string" ? u2 : u2.username || u2.name || ""; } catch (e) {}
        return "";
    },

    _validateTargetPath: function (path) {
        SYNO.SDS.iCloudSync.ensureWritable(this.appWin, path);
    },

    _field: function (name) {
        return this.settingsForm.getForm().findField(name);
    },

    loadConfig: function (accountId) {
        var self = this;
        this.currentAccountId = accountId;
        this._loadSeq = (this._loadSeq || 0) + 1;
        var seq = this._loadSeq;

        if (this.part === "folder") {
            this.setImmichMode("off");
            this.appWin.apiRequest("immich", { action: "get", account_id: accountId }, function (success, data) {
                if (seq === self._loadSeq && success && data) self.setImmichMode(data.mode, data.keep_local_copy !== false);
            });
        }

        this.settingsForm.getForm().reset();

        this.appWin.apiRequest("config", {
            action: "get",
            account_id: accountId
        }, function (success, data) {
            if (seq !== self._loadSeq) return;
            if (!success || !data) return;

            if (self.targetDirField) self.targetDirField.setValue(data.target_dir || "");
            var f = self._field.bind(self);
            if (f("sync_interval")) f("sync_interval").setValue(data.sync_interval_hours != null ? data.sync_interval_hours : 6);

            if (data.photostream) {
                if (f("ps_folder")) f("ps_folder").setValue(data.photostream.folder_structure || "year_month");
            }
            if (data.albums) {
                if (f("album_folder")) f("album_folder").setValue(data.albums.folder_structure || "flat");
                if (f("album_dedup")) f("album_dedup").setValue(data.albums.deduplicate_hardlinks !== false);
            }

            if (f("filenames")) f("filenames").setValue(data.filenames || "original");
            if (f("conflict")) f("conflict").setValue(data.conflict || "skip");
            if (f("formats")) f("formats").setValue(data.formats || "original");
            if (f("jpg_quality")) {
                f("jpg_quality").setValue(data.jpg_quality || 85);
                f("jpg_quality").setVisible((data.formats || "original") !== "original");
            }
            if (f("format_folders")) f("format_folders").setValue(!!data.format_folders);
            if (f("live_photos")) f("live_photos").setValue(!!data.live_photos);
            if (f("raw_pairs")) f("raw_pairs").setValue(!!data.raw_pairs);
            if (f("edited_photos")) f("edited_photos").setValue(!!data.edited_photos);
            if (f("parallel_downloads")) f("parallel_downloads").setValue(data.parallel_downloads || 4);
            if (f("xmp_sidecars")) f("xmp_sidecars").setValue(!!data.xmp_sidecars);
        });
    },

    // Only the fields of this part — the other tab's unsaved edits must not
    // be overwritten, and the backend merges nested sections key by key.
    _collect: function () {
        var f = this._field.bind(this);
        if (this.part === "folder") {
            return {
                target_dir: this.targetDirField.getValue(),
                photostream: { folder_structure: f("ps_folder").getValue() },
                albums: {
                    folder_structure: f("album_folder").getValue(),
                    deduplicate_hardlinks: f("album_dedup").getValue()
                },
                filenames: f("filenames").getValue(),
                conflict: f("conflict").getValue(),
                formats: f("formats").getValue(),
                jpg_quality: parseInt(f("jpg_quality").getValue(), 10) || 85,
                format_folders: f("format_folders").getValue()
            };
        }
        // 0 means manual only, so no "|| 6" fallback here
        var interval = parseInt(f("sync_interval").getValue(), 10);
        return {
            sync_interval_hours: isNaN(interval) ? 6 : interval,
            xmp_sidecars: f("xmp_sidecars").getValue(),
            parallel_downloads: parseInt(f("parallel_downloads").getValue(), 10) || 4,
            live_photos: f("live_photos").getValue(),
            raw_pairs: f("raw_pairs").getValue(),
            edited_photos: f("edited_photos").getValue()
        };
    },

    saveConfig: function (onSaved) {
        if (!this.currentAccountId) return;
        var configData = this._collect();

        var dsmUser = this._getDsmUser();

        var self = this;
        var accountId = this.currentAccountId;
        var sendConfig = function (targetAction) {
            var params = {
                action: "set",
                account_id: accountId,
                dsm_user: dsmUser,
                config: Ext.encode(configData)
            };
            if (targetAction) params.target_action = targetAction;

            self.appWin.apiRequest("config", params, function (success, data, errMsg, errObj) {
                if (success && onSaved) onSaved();
                if (!success) {
                    // Backend signals that target_dir changed and there's
                    // existing synced data. Ask the user what to do and retry.
                    if (errObj && errObj.target_dir_changed) {
                        var n = errObj.manifest_total || 0;
                        var oldDir = errObj.old_target_dir || "";
                        var newDir = errObj.new_target_dir || "";
                        var msg = SYNO.SDS.iCloudSync._T("settings:msg_target_dir_changed", [
                            Ext.util.Format.htmlEncode(oldDir),
                            Ext.util.Format.htmlEncode(newDir),
                            n.toLocaleString("de-DE")
                        ]);
                        SYNO.SDS.iCloudSync._showTargetMoveDialog(
                            SYNO.SDS.iCloudSync._T("settings:dialog_change_target_dir"), msg, function (choice) {
                                if (choice === "cancel") return;
                                if (choice === "move") {
                                    // Save first with target_action=move, then launch move_runner
                                    sendConfig("move");
                                    self.appWin.apiRequest("move", {
                                        action: "start",
                                        account_id: accountId,
                                        old_dir: oldDir,
                                        new_dir: newDir
                                    }, function (ok, d, em) {
                                        if (!ok) {
                                            SYNO.SDS.iCloudSync._showMsg(
                                                SYNO.SDS.iCloudSync._T("overview:status_error"), Ext.util.Format.htmlEncode(em || SYNO.SDS.iCloudSync._T("settings:error_move_not_started")), "error");
                                        }
                                    });
                                } else if (choice === "clear") {
                                    sendConfig("clear");
                                }
                            }
                        );
                        return;
                    }
                    SYNO.SDS.iCloudSync._showMsg(
                        SYNO.SDS.iCloudSync._T("overview:status_error"),
                        Ext.util.Format.htmlEncode(errMsg || SYNO.SDS.iCloudSync._T("settings:error_save_failed")),
                        "error"
                    );
                }
            });
        };
        sendConfig("");
    },

    resetDefaults: function () {
        if (!this.currentAccountId) return;
        var self = this;
        var accountId = this.currentAccountId;
        SYNO.SDS.iCloudSync._showDialog({
            title: SYNO.SDS.iCloudSync._T("settings:confirm_reset_defaults_title"),
            msg: SYNO.SDS.iCloudSync._T("settings:confirm_reset_defaults"),
            level: "question",
            buttons: [
                { text: SYNO.SDS.iCloudSync._T("common:cancel"), choice: "cancel" },
                { text: SYNO.SDS.iCloudSync._T("settings:btn_reset_defaults"), primary: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice !== "ok") return;
                self.appWin.apiRequest("config", {
                    action: "reset_defaults",
                    account_id: accountId
                }, function (success, data, errMsg) {
                    if (success) {
                        // Both setting tabs show parts of this config
                        Ext.ComponentMgr.all.each(function (c) {
                            if (c instanceof SYNO.SDS.iCloudSync.SyncSettings && c.currentAccountId === accountId) {
                                c.loadConfig(accountId);
                            }
                        });
                        SYNO.SDS.iCloudSync._showMsg(
                            SYNO.SDS.iCloudSync._T("settings:confirm_reset_defaults_title"),
                            SYNO.SDS.iCloudSync._T("settings:msg_reset_defaults_ok"), "info");
                    } else {
                        SYNO.SDS.iCloudSync._showMsg(
                            SYNO.SDS.iCloudSync._T("overview:status_error"),
                            Ext.util.Format.htmlEncode(errMsg || SYNO.SDS.iCloudSync._T("settings:msg_reset_failed")), "error");
                    }
                });
            }
        });
    },

    resetDatabase: function () {
        if (!this.currentAccountId) return;
        var self = this;
        var accountId = this.currentAccountId;
        SYNO.SDS.iCloudSync._showDialog({
            title: SYNO.SDS.iCloudSync._T("settings:confirm_reset_database_title"),
            msg: SYNO.SDS.iCloudSync._T("settings:confirm_reset_database"),
            level: "question",
            buttons: [
                { text: SYNO.SDS.iCloudSync._T("common:cancel"), choice: "cancel" },
                { text: SYNO.SDS.iCloudSync._T("settings:btn_reset_database"), primary: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice !== "ok") return;
                self.appWin.apiRequest("config", {
                    action: "reset_database",
                    account_id: accountId
                }, function (success, data, errMsg) {
                    if (success) {
                        SYNO.SDS.iCloudSync._showMsg(
                            SYNO.SDS.iCloudSync._T("settings:confirm_reset_database_title"),
                            SYNO.SDS.iCloudSync._T("settings:msg_reset_database_ok"), "info");
                    } else {
                        SYNO.SDS.iCloudSync._showMsg(
                            SYNO.SDS.iCloudSync._T("overview:status_error"),
                            Ext.util.Format.htmlEncode(errMsg || SYNO.SDS.iCloudSync._T("settings:msg_reset_failed")), "error");
                    }
                });
            }
        });
    }
});

// --- Log Viewer (Placeholder) ---
// --- Notifications Tab (global: email / webhook, #89) ---
// DSM cannot email 3rd-party notifications, so the app brings its own SMTP
// and webhook settings. They apply to all accounts.
Ext.define("SYNO.SDS.iCloudSync.NotificationSettings", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this;
        var T = SYNO.SDS.iCloudSync._T;

        this.saveBtn = new SYNO.ux.Button({
            text: T("common:save"),
            btnStyle: "blue",
            handler: function () { self.saveSettings(); }
        });

        var embedded = !!config.embedded;

        this.form = new SYNO.ux.FormPanel({
            border: false,
            autoScroll: !embedded,
            autoHeight: embedded,
            bodyStyle: "padding: 20px; background: #fff;",
            labelWidth: 140,
            defaults: { anchor: "100%" },
            items: [
                { xtype: "displayfield", hideLabel: true, hidden: !embedded,
                  value: '<div style="font-size: 15px; color: #057feb; margin-bottom: 6px;">' + T("settings:section_notifications") + '</div>' },
                { xtype: "displayfield", hideLabel: true,
                  value: '<div style="font-size: 13px; color: #555; margin-bottom: 12px;">' + T("notify:intro") + '</div>' },
                { xtype: "syno_fieldset", title: T("notify:section_email"), defaults: { anchor: "100%" }, items: [
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "email_enabled",
                      boxLabel: T("notify:checkbox_email") },
                    { xtype: "syno_textfield", fieldLabel: T("notify:label_host"), name: "smtp_host",
                      emptyText: "smtp.example.com" },
                    { xtype: "syno_numberfield", fieldLabel: T("notify:label_port"), name: "smtp_port",
                      minValue: 1, maxValue: 65535, allowDecimals: false, value: 587, width: 80, anchor: "" },
                    { xtype: "syno_combobox", fieldLabel: T("notify:label_security"), name: "smtp_security",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["starttls", T("notify:security_starttls")],
                          ["ssl", T("notify:security_ssl")],
                          ["none", T("notify:security_none")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: "starttls",
                      listeners: {
                          select: function (combo, record) {
                              var port = self._field("smtp_port");
                              var v = record.get("val");
                              if (port) port.setValue(v === "ssl" ? 465 : (v === "none" ? 25 : 587));
                          }
                      } },
                    { xtype: "syno_textfield", fieldLabel: T("notify:label_username"), name: "smtp_username" },
                    { xtype: "syno_textfield", fieldLabel: T("notify:label_password"), name: "smtp_password",
                      inputType: "password" },
                    { xtype: "syno_textfield", fieldLabel: T("notify:label_sender"), name: "smtp_sender",
                      emptyText: T("notify:placeholder_sender") },
                    { xtype: "syno_textfield", fieldLabel: T("notify:label_recipients"), name: "smtp_recipients",
                      emptyText: T("notify:placeholder_recipients") },
                    { xtype: "container", style: "margin: 4px 0 0 145px;", items: [
                        new SYNO.ux.Button({
                            text: T("notify:btn_test_email"),
                            handler: function () { self.sendTest("email", this); }
                        })
                    ]}
                ]},
                { xtype: "syno_fieldset", title: T("notify:section_webhook"), defaults: { anchor: "100%" }, items: [
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "webhook_enabled",
                      boxLabel: T("notify:checkbox_webhook") },
                    { xtype: "syno_combobox", fieldLabel: T("notify:label_format"), name: "webhook_format",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["json", T("notify:format_json")],
                          ["ntfy", T("notify:format_ntfy")],
                          ["discord", T("notify:format_discord")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false,
                      value: "json" },
                    { xtype: "syno_textfield", fieldLabel: T("notify:label_url"), name: "webhook_url",
                      emptyText: T("notify:placeholder_url") },
                    { xtype: "displayfield", hideLabel: true,
                      value: '<div style="font-size: 11px; color: #888; margin: 2px 0 0 145px;">' + T("notify:help_webhook") + '</div>' },
                    { xtype: "container", style: "margin: 4px 0 0 145px;", items: [
                        new SYNO.ux.Button({
                            text: T("notify:btn_test_webhook"),
                            handler: function () { self.sendTest("webhook", this); }
                        })
                    ]}
                ]}
            ],
            fbar: embedded ? undefined : { items: [this.saveBtn] }
        });

        var cfg = Ext.apply(embedded ? {
            border: false,
            items: [this.form]
        } : {
            title: T("notify:tab"),
            layout: "fit",
            border: false,
            items: [this.form],
            listeners: {
                activate: function () { self.loadSettings(); }
            }
        }, config);

        delete cfg.appWin;
        delete cfg.embedded;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    _field: function (name) {
        return this.form.getForm().findField(name);
    },

    loadSettings: function () {
        var self = this;
        this.appWin.apiRequest("notify", { action: "get" }, function (success, data) {
            if (!success || !data || !data.email) return;
            self._apply(data);
        });
    },

    _apply: function (data) {
        var f = this._field.bind(this);
        var email = data.email, webhook = data.webhook || {};
        f("email_enabled").setValue(!!email.enabled);
        f("smtp_host").setValue(email.host || "");
        f("smtp_port").setValue(email.port || 587);
        f("smtp_security").setValue(email.security || "starttls");
        f("smtp_username").setValue(email.username || "");
        f("smtp_password").setValue("");
        var pw = f("smtp_password");
        pw.emptyText = email.has_password ? SYNO.SDS.iCloudSync._T("notify:placeholder_password_saved") : "";
        pw.applyEmptyText();
        f("smtp_sender").setValue(email.sender || "");
        f("smtp_recipients").setValue(email.recipients || "");
        f("webhook_enabled").setValue(!!webhook.enabled);
        f("webhook_format").setValue(webhook.format || "json");
        f("webhook_url").setValue(webhook.url || "");
    },

    _collect: function () {
        var f = this._field.bind(this);
        return {
            email: {
                enabled: f("email_enabled").getValue(),
                host: f("smtp_host").getValue(),
                port: parseInt(f("smtp_port").getValue(), 10) || 0,
                security: f("smtp_security").getValue(),
                username: f("smtp_username").getValue(),
                password: f("smtp_password").getValue(),
                sender: f("smtp_sender").getValue(),
                recipients: f("smtp_recipients").getValue()
            },
            webhook: {
                enabled: f("webhook_enabled").getValue(),
                format: f("webhook_format").getValue(),
                url: f("webhook_url").getValue()
            }
        };
    },

    saveSettings: function (onSaved) {
        var self = this;
        var T = SYNO.SDS.iCloudSync._T;
        this.saveBtn.setDisabled(true);
        this.appWin.apiRequest("notify", {
            action: "set",
            settings: Ext.encode(this._collect())
        }, function (success, data, errMsg) {
            self.saveBtn.setDisabled(false);
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"),
                    Ext.util.Format.htmlEncode(errMsg || T("settings:error_save_failed")), "error");
                return;
            }
            self._apply(data);
            if (onSaved) { onSaved(); return; }
            SYNO.SDS.iCloudSync._showMsg(T("notify:tab"), T("notify:msg_saved"), "info");
        });
    },

    sendTest: function (channel, btn) {
        var T = SYNO.SDS.iCloudSync._T;
        if (btn && btn.setDisabled) btn.setDisabled(true);
        this.appWin.apiRequest("notify", {
            action: "test",
            channel: channel,
            settings: Ext.encode(this._collect())
        }, function (success, data, errMsg) {
            if (btn && btn.setDisabled) btn.setDisabled(false);
            if (success) {
                SYNO.SDS.iCloudSync._showMsg(T("notify:tab"), T("notify:msg_test_ok"), "info");
            } else {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"),
                    T("notify:msg_test_failed", [Ext.util.Format.htmlEncode(errMsg || "")]), "error");
            }
        }, 60000);
    }
});

// --- Settings Tab: account-wide sync options + global notifications ---
Ext.define("SYNO.SDS.iCloudSync.GeneralSettings", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this;
        var T = SYNO.SDS.iCloudSync._T;

        this.syncPart = new SYNO.SDS.iCloudSync.SyncSettings({ appWin: config.appWin, part: "general" });

        // Per account, like the general part — placed last as it is rarely needed
        this.maintenancePart = new SYNO.ux.FormPanel({
            border: false,
            autoHeight: true,
            bodyStyle: "padding: 0 20px 20px 20px; background: #fff;",
            labelWidth: 140,
            items: [
                { xtype: "syno_fieldset", title: SYNO.SDS.iCloudSync._T("settings:section_maintenance"), items: [
                    { xtype: "container", layout: "hbox", style: "margin: 4px 0;", items: [
                        new SYNO.ux.Button({
                            text: SYNO.SDS.iCloudSync._T("settings:btn_reset_defaults"),
                            handler: function () { self.syncPart.resetDefaults(); }
                        }),
                        { xtype: "box", width: 10 },
                        new SYNO.ux.Button({
                            text: SYNO.SDS.iCloudSync._T("settings:btn_reset_database"),
                            handler: function () { self.syncPart.resetDatabase(); }
                        })
                    ]}
                ]}
            ]
        });

        this.saveBtn = new SYNO.ux.Button({
            text: T("common:save"),
            btnStyle: "blue",
            handler: function () { self.save(); }
        });

        var cfg = Ext.apply({
            title: T("tab:settings"),
            layout: "fit",
            border: false,
            items: [{
                xtype: "container",
                autoScroll: true,
                style: "background: #fff;",
                items: [this.syncPart, this.maintenancePart]
            }],
            fbar: { items: [this.saveBtn] }
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    loadAccount: function (accountId) {
        this.syncPart.loadConfig(accountId);
    },

    clearAccount: function () {
        this.syncPart.currentAccountId = null;
    },

    setSyncRunning: function (running) {
        this.syncPart.setSyncRunning(running);
    },

    // Account options are rejected while a sync runs (their fields are
    // disabled then)
    save: function () {
        var T = SYNO.SDS.iCloudSync._T;
        if (!this.syncPart.currentAccountId || this.syncPart._syncRunning) return;
        this.syncPart.saveConfig(function () {
            SYNO.SDS.iCloudSync._showMsg(T("tab:settings"), T("settings:msg_saved"), "info");
        });
    }
});

// --- Immich Tab (per account) ---
Ext.define("SYNO.SDS.iCloudSync.ImmichSettings", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this;
        var T = SYNO.SDS.iCloudSync._T;
        var enc = Ext.util.Format.htmlEncode;

        this.saveBtn = new SYNO.ux.Button({
            text: T("common:save"),
            btnStyle: "blue",
            handler: function () { self.saveSettings(); }
        });

        this.testBtn = new SYNO.ux.Button({
            text: T("immich:btn_test"),
            handler: function () { self.testConnection(); }
        });

        this.libraryStore = new Ext.data.ArrayStore({ fields: ["id", "label"], data: [] });

        var help = function (key) {
            return new Ext.BoxComponent({ hidden: true, html:
                '<div style="font-size: 11px; color: #888; margin: 2px 0 6px 145px;">' + T(key) + '</div>' });
        };
        this.scanHelp = help("immich:help_scan");
        this.uploadHelp = help("immich:help_upload");
        this.sharedHelp = help("immich:help_shared_albums");
        this.failedBox = new Ext.Container({
            hidden: true, layout: "hbox", style: "margin: 4px 0 0 145px;",
            items: [
                new SYNO.ux.Button({ text: T("immich:btn_show_failed"), handler: function () { self.showFailed(); } }),
                { xtype: "box", width: 10 },
                new SYNO.ux.Button({ text: T("immich:btn_retry_failed"), handler: function () { self.retryFailed(); } })
            ]
        });

        this.form = new SYNO.ux.FormPanel({
            border: false,
            autoScroll: true,
            bodyStyle: "padding: 20px; background: #fff;",
            labelWidth: 140,
            defaults: { anchor: "100%" },
            items: [
                { xtype: "displayfield", hideLabel: true,
                  value: '<div style="font-size: 13px; color: #555; margin-bottom: 12px;">' + T("immich:intro") + '</div>' },
                { xtype: "syno_fieldset", title: T("immich:section_connection"), defaults: { anchor: "100%" }, items: [
                    { xtype: "syno_textfield", fieldLabel: T("immich:label_url"), name: "immich_url",
                      emptyText: "http://192.168.1.10:2283" },
                    { xtype: "syno_textfield", fieldLabel: T("immich:label_api_key"), name: "immich_api_key",
                      inputType: "password" },
                    { xtype: "displayfield", hideLabel: true,
                      value: '<div style="font-size: 11px; color: #888; margin: 2px 0 0 145px;">' + T("immich:help_api_key") + '</div>' },
                    { xtype: "container", style: "margin: 4px 0 0 145px;", items: [this.testBtn] },
                    { xtype: "displayfield", hideLabel: true, name: "immich_test_result", value: "" }
                ]},
                { xtype: "syno_fieldset", title: T("immich:section_after_sync"), defaults: { anchor: "100%" }, items: [
                    { xtype: "syno_combobox", fieldLabel: T("immich:label_mode"), name: "immich_mode",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["off", T("immich:mode_off")],
                          ["scan", T("immich:mode_scan")],
                          ["upload", T("immich:mode_upload")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false, value: "off",
                      listeners: { select: function (c, rec) { self._modeUi(rec.get("val")); } } },
                    { xtype: "syno_combobox", fieldLabel: T("immich:label_library"), name: "immich_library", hidden: true,
                      store: this.libraryStore,
                      // Library names come from the Immich server — never render them as HTML
                      tpl: '<tpl for="."><div class="x-combo-list-item">{label:htmlEncode}</div></tpl>',
                      displayField: "label", valueField: "id",
                      mode: "local", triggerAction: "all", editable: false,
                      emptyText: T("immich:placeholder_library") },
                    this.scanHelp,
                    this.uploadHelp,
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "immich_sync_albums",
                      boxLabel: T("immich:checkbox_albums"), hidden: true, checked: true },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "immich_sync_favorites",
                      boxLabel: T("immich:checkbox_favorites"), hidden: true, checked: true },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "immich_sync_location",
                      boxLabel: T("immich:checkbox_location"), hidden: true, checked: true },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "immich_shared_albums",
                      boxLabel: T("immich:checkbox_shared_albums"), hidden: true },
                    this.sharedHelp,
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "immich_keep_local",
                      boxLabel: T("immich:checkbox_keep_local"), hidden: true, checked: true,
                      listeners: { check: function (cb, checked) { if (!checked) self._confirmNoLocalCopy(cb); } } },
                    { xtype: "displayfield", hideLabel: true, name: "immich_last_scan", value: "" },
                    this.failedBox
                ]}
            ],
            fbar: { items: [this.saveBtn] }
        });

        var cfg = Ext.apply({
            title: T("immich:tab"),
            layout: "fit",
            border: false,
            items: [this.form],
            listeners: {
                activate: function () { if (self.accountId) self.loadSettings(); }
            }
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this._enc = enc;
        this.callParent([cfg]);
    },

    _field: function (name) {
        return this.form.getForm().findField(name);
    },

    loadAccount: function (accountId) {
        this.accountId = accountId;
        this._setResult("");
        if (this.isVisible()) this.loadSettings();
    },

    loadSettings: function () {
        var self = this;
        var accountId = this.accountId;
        this.appWin.apiRequest("immich", { action: "get", account_id: accountId }, function (success, data) {
            if (!success || !data || accountId !== self.accountId) return;
            self._apply(data);
        });
    },

    _apply: function (data) {
        var T = SYNO.SDS.iCloudSync._T;
        var f = this._field.bind(this);
        f("immich_url").setValue(data.url || "");
        var key = f("immich_api_key");
        key.setValue("");
        key.emptyText = data.has_api_key ? T("immich:placeholder_key_saved") : "";
        key.applyEmptyText();
        f("immich_mode").setValue(data.mode || "off");
        f("immich_sync_albums").setValue(data.sync_albums !== false);
        f("immich_sync_favorites").setValue(data.sync_favorites !== false);
        f("immich_sync_location").setValue(data.sync_location !== false);
        f("immich_shared_albums").setValue(!!data.upload_shared_albums);
        this._applying = true;
        f("immich_keep_local").setValue(data.keep_local_copy !== false);
        this._applying = false;
        this._modeUi(data.mode || "off");
        // Show the saved library until a connection test lists them all
        this.libraryStore.loadData(data.library_id ? [[data.library_id, data.library_name || data.library_id]] : []);
        f("immich_library").setValue(data.library_id || "");
        this._showState(data.state || {});
    },

    _modeUi: function (mode) {
        this._field("immich_library").setVisible(mode === "scan");
        this.scanHelp.setVisible(mode === "scan");
        this.uploadHelp.setVisible(mode === "upload");
        this.sharedHelp.setVisible(mode === "upload");
        var self = this;
        ["immich_sync_albums", "immich_sync_favorites", "immich_sync_location", "immich_shared_albums", "immich_keep_local"].forEach(function (n) {
            self._field(n).setVisible(mode === "upload");
        });
        this.failedBox.setVisible(mode === "upload");
        this.doLayout();
    },

    _showState: function (state) {
        var T = SYNO.SDS.iCloudSync._T, enc = this._enc;
        var html = "";
        var mode = this._field("immich_mode").getValue();
        if (mode === "upload" && state.last_upload_at) {
            html = T("immich:last_upload", [enc(SYNO.SDS.iCloudSync.fmtDate(state.last_upload_at)),
                state.uploaded || 0, state.duplicates || 0, state.failed || 0]);
            if (state.favorited || state.located) {
                html += "<br>" + T("immich:last_extras", [state.favorited || 0, state.located || 0]);
            }
            if (state.deleted_local) {
                html += "<br>" + T("immich:last_deleted", [state.deleted_local]);
            }
            if (state.upload_error) {
                html += '<br><span style="color:#c00;">' + enc(state.upload_error) + '</span>';
            }
        } else if (mode === "scan" && state.last_scan_at) {
            var when = SYNO.SDS.iCloudSync.fmtDate(state.last_scan_at);
            html = state.last_scan_ok
                ? T("immich:last_scan_ok", [enc(when)])
                : '<span style="color:#c00;">' + T("immich:last_scan_failed", [enc(when), enc(state.last_scan_error || "")]) + '</span>';
        }
        this._field("immich_last_scan").setValue(
            html ? '<div style="font-size: 12px; color: #555; margin: 6px 0 0 145px;">' + html + '</div>' : "");
    },

    _setResult: function (html) {
        var f = this._field("immich_test_result");
        if (f) f.setValue(html ? '<div style="font-size: 12px; margin: 8px 0 0 145px;">' + html + '</div>' : "");
    },

    _collect: function () {
        var f = this._field.bind(this);
        var libId = f("immich_library").getValue() || "";
        var rec = libId ? this.libraryStore.getAt(this.libraryStore.find("id", libId)) : null;
        return {
            url: f("immich_url").getValue(),
            api_key: f("immich_api_key").getValue(),
            mode: f("immich_mode").getValue(),
            library_id: libId,
            library_name: rec ? rec.get("label") : "",
            sync_albums: f("immich_sync_albums").getValue(),
            sync_favorites: f("immich_sync_favorites").getValue(),
            sync_location: f("immich_sync_location").getValue(),
            upload_shared_albums: f("immich_shared_albums").getValue(),
            keep_local_copy: f("immich_keep_local").getValue()
        };
    },

    testConnection: function () {
        var self = this, T = SYNO.SDS.iCloudSync._T, enc = this._enc;
        if (!this.accountId) return;
        this.testBtn.setDisabled(true);
        this._setResult('<span style="color:#666;">' + T("immich:testing") + '</span>');
        this.appWin.apiRequest("immich", {
            action: "test",
            account_id: this.accountId,
            settings: Ext.encode(this._collect())
        }, function (success, data, errMsg) {
            self.testBtn.setDisabled(false);
            if (!success) {
                self._setResult('<span style="color:#c00;">' + T("immich:test_failed", [enc(errMsg || "")]) + '</span>');
                return;
            }
            var html = '<span style="color:#3a3;">' + T("immich:test_ok", [enc(data.version), enc(data.user)]) + '</span>';
            (data.warnings || []).forEach(function (w) {
                html += '<br><span style="color:#c80;">' + enc(w) + '</span>';
            });
            self._setResult(html);
            if (data.libraries && data.libraries.length) {
                var combo = self._field("immich_library"), current = combo.getValue();
                self.libraryStore.loadData(data.libraries.map(function (l) {
                    var label = l.name + (l.paths && l.paths.length ? " (" + l.paths.join(", ") + ")" : "");
                    return [l.id, label];
                }));
                combo.setValue(current);
            }
        }, 60000);
    },

    // Deleting local files is the one irreversible step of the upload
    // mode, so switching the copy off has to be confirmed.
    _confirmNoLocalCopy: function (cb) {
        if (this._applying) return;
        var T = SYNO.SDS.iCloudSync._T;
        SYNO.SDS.iCloudSync._showDialog({
            title: T("immich:confirm_no_copy_title"),
            msg: T("immich:confirm_no_copy"),
            level: "question", width: 520, height: 260,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: T("immich:btn_delete_local"), primary: true, choice: "ok" }
            ],
            onClick: function (choice) { if (choice !== "ok") cb.setValue(true); }
        });
    },

    showFailed: function () {
        var T = SYNO.SDS.iCloudSync._T, enc = this._enc;
        this.appWin.apiRequest("immich", { action: "failed", account_id: this.accountId }, function (success, data, errMsg) {
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), enc(errMsg || ""), "error");
                return;
            }
            var files = data.files || [];
            var html = files.length ? files.slice(0, 50).map(function (f) {
                return "<b>" + enc(f.filename || f.record_id) + "</b><br>" + enc(f.last_error || "");
            }).join("<br><br>") : T("immich:no_failed");
            if (files.length > 50) html += "<br><br>…";
            SYNO.SDS.iCloudSync._showDialog({ title: T("immich:btn_show_failed"),
                msg: '<div style="max-height: 300px; overflow: auto;">' + html + '</div>',
                level: "info", width: 560, height: 420 });
        });
    },

    retryFailed: function () {
        var T = SYNO.SDS.iCloudSync._T;
        this.appWin.apiRequest("immich", { action: "retry", account_id: this.accountId }, function (success, data) {
            SYNO.SDS.iCloudSync._showMsg(T("immich:tab"),
                success ? T("immich:msg_retry", [data.count || 0]) : T("settings:error_save_failed"),
                success ? "info" : "error");
        });
    },

    saveSettings: function () {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        if (!this.accountId) return;
        this.saveBtn.setDisabled(true);
        this.appWin.apiRequest("immich", {
            action: "set",
            account_id: this.accountId,
            settings: Ext.encode(this._collect())
        }, function (success, data, errMsg) {
            self.saveBtn.setDisabled(false);
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"),
                    Ext.util.Format.htmlEncode(errMsg || T("settings:error_save_failed")), "error");
                return;
            }
            self._apply(data);
            Ext.ComponentMgr.all.each(function (c) {
                if (c instanceof SYNO.SDS.iCloudSync.SyncSettings && c.currentAccountId === self.accountId) {
                    c.setImmichMode(data.mode, data.keep_local_copy !== false);
                }
            });
            SYNO.SDS.iCloudSync._showMsg(T("immich:tab"), T("immich:msg_saved"), "info");
        });
    }
});

// --- Free iCloud storage (per account), see lib/free_icloud.py ---
Ext.define("SYNO.SDS.iCloudSync.FreeIcloudSettings", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        var changed = function () { self._buttons(); };
        this.albums = {};  // to keep: {record: title}
        this.scanBtn = new SYNO.ux.Button({ text: T("free:btn_scan"), btnStyle: "blue", handler: function () { self._scan(); } });
        this.listBtn = new SYNO.ux.Button({ text: T("free:btn_list"), handler: function () { self._showList(0); } });
        this.deleteBtn = new SYNO.ux.Button({ text: T("free:btn_delete"), btnStyle: "red", handler: function () { self._delete(); } });
        this.stopBtn = new SYNO.ux.Button({ text: T("free:btn_stop"), handler: function () { self._request({ action: "stop" }); } });
        var gap = function () { return { xtype: "box", width: 10 }; };
        this.form = new SYNO.ux.FormPanel({
            border: false,
            autoScroll: true,
            padding: "16px 20px",
            labelWidth: 160,
            items: [
                { xtype: "displayfield", hideLabel: true,
                  value: '<div style="font-size: 13px; color: #555; margin-bottom: 8px;">' + T("free:intro") + '</div>' },
                { xtype: "displayfield", hideLabel: true,
                  value: '<div style="font-size: 13px; color: #b8860b; margin-bottom: 12px;">' + T("free:backup_hint") + '</div>' },
                { xtype: "syno_combobox", fieldLabel: T("free:label_days"), name: "free_days", width: 220,
                  store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                      [30, T("free:days", [30])], [60, T("free:days", [60])], [90, T("free:days", [90])],
                      [365, T("free:year")], [730, T("free:years", [2])], [1095, T("free:years", [3])],
                      [0, T("free:date")]
                  ]}),
                  displayField: "label", valueField: "val",
                  mode: "local", triggerAction: "all", editable: false, value: 365,
                  listeners: { select: changed } },
                { xtype: "syno_textfield", fieldLabel: T("free:label_before"), name: "free_before", width: 220,
                  emptyText: "2024-12-31", hidden: true, enableKeyEvents: true, listeners: { keyup: changed, change: changed } },
                { xtype: "syno_checkbox", fieldLabel: T("free:label_keep"), name: "free_favorites", checked: true,
                  boxLabel: T("free:keep_favorites"), listeners: { check: changed } },
                { xtype: "displayfield", fieldLabel: " ", labelSeparator: "", name: "free_albums", value: "" },
                { xtype: "container", layout: "hbox", height: 36, style: "margin: 14px 0 4px;",
                  items: [this.scanBtn, gap(), this.listBtn, gap(), this.deleteBtn, gap(), this.stopBtn] },
                { xtype: "displayfield", hideLabel: true, name: "free_state", value: "" },
                { xtype: "syno_checkbox", hideLabel: true, name: "free_auto", boxLabel: T("free:auto"),
                  listeners: { check: function (cb, on) { self._setAuto(on); } } },
                { xtype: "displayfield", hideLabel: true,
                  value: '<div style="font-size: 12px; color: #555; margin: 0 0 0 22px;">' + T("free:auto_hint") + '</div>' }
            ]
        });
        var cfg = Ext.apply({
            title: T("free:tab"),
            layout: "fit",
            border: false,
            items: [this.form],
            listeners: {
                activate: function () { self._request({ action: "get" }); },
                afterrender: function () {
                    self.body.on("click", function (e) { e.stopEvent(); self._chooseAlbums(); }, null,
                        { delegate: "a.ics-free-albums" });
                }
            }
        }, config);
        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    loadAccount: function (accountId) {
        if (accountId !== this.accountId) this.data = this._shown = null;
        this.accountId = accountId;
        if (this.isVisible()) this._request({ action: "get" });
    },

    _field: function (name) { return this.form.getForm().findField(name); },

    // Every answer except list and albums is the whole state
    _request: function (params) {
        var self = this, accountId = this.accountId, T = SYNO.SDS.iCloudSync._T;
        if (!accountId) return;
        this.appWin.apiRequest("free_icloud", Ext.apply({ account_id: accountId }, params), function (success, data, errMsg) {
            if (accountId !== self.accountId) return;
            if (success) { self._apply(data); return; }
            if (self.data) self._apply(self.data);
            if (params.action !== "get") {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), Ext.util.Format.htmlEncode(errMsg || ""), "error");
            }
        });
    },

    _busy: function () {
        var status = this.data && this.data.state.status;
        return status === "scan" || status === "delete";
    },

    _rules: function () {
        var days = parseInt(this._field("free_days").getValue(), 10) || 0;
        return { days: days, before: days ? "" : String(this._field("free_before").getValue() || "").trim(),
                 favorites: !!this._field("free_favorites").getValue(), albums: this.albums };
    },

    // The rules in the form are those of the saved scan
    _same: function () {
        var key = function (r) {
            return Ext.encode([r.days, r.before, r.favorites, Object.keys(r.albums).sort()]);
        };
        return !!this.data && key(this._rules()) === key(this.data.rules);
    },

    _buttons: function () {
        var data = this.data, busy = this._busy(), T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode;
        var scan = data && data.state.scan, found = !!(scan && scan.count);
        var titles = Object.keys(this.albums).map(function (k) { return this.albums[k]; }, this);
        this._field("free_before").setVisible(this._rules().days === 0);
        this._field("free_albums").setValue(
            (titles.length ? T("free:keep_albums", [enc(titles.join(", "))]) : T("free:keep_no_albums")) +
            ' <a href="#" class="ics-free-albums" style="color:#057feb;text-decoration:underline;">' + T("free:btn_albums") + '</a>');
        this.scanBtn.setDisabled(!data || busy);
        this.listBtn.setDisabled(busy || !found);
        this.deleteBtn.setDisabled(busy || !found || !data.scan_valid || !this._same());
        this.stopBtn.setDisabled(!busy);
        this._field("free_auto").setDisabled(!data || busy || (!data.auto && !this._same()));
    },

    _apply: function (data) {
        var self = this, rules = data.rules;
        this.data = data;
        // What the user is changing right now stays
        var saved = Ext.encode(rules);
        if (this._shown !== saved) {
            this._shown = saved;
            this._field("free_days").setValue(rules.days);
            this._field("free_before").setValue(rules.before);
            this._field("free_favorites").setValue(rules.favorites);
            this.albums = Ext.apply({}, rules.albums);
        }
        this._applying = true;
        this._field("free_auto").setValue(data.auto);
        this._applying = false;
        this._field("free_state").setValue('<div style="font-size: 13px; line-height: 1.6; margin: 8px 0 14px;">' +
            this._stateText(data.state) + '</div>');
        this._buttons();
        if (this._timer) clearTimeout(this._timer);
        this._timer = null;
        if (this._busy() && this.isVisible()) {
            this._timer = setTimeout(function () { self._request({ action: "get" }); }, 2000);
        }
    },

    _kept: function (kept) {
        var T = SYNO.SDS.iCloudSync._T;
        var lines = ["recent", "favorite", "album", "not_saved", "special", "restored", "no_date", "shared", "gone"].filter(function (k) {
            return kept && kept[k];
        }).map(function (k) { return T("free:kept_" + k, [kept[k]]); });
        return lines.length ? "<br>" + T("free:kept") + " " + lines.join(", ") : "";
    },

    _resultText: function (r) {
        var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode;
        return T("free:deleted", [r.deleted || 0, SYNO.SDS.iCloudSync.Drive.fmtSize(r.size), enc(SYNO.SDS.iCloudSync.fmtDate(r.at))]) +
            (r.failed ? " " + T("free:failed", [r.failed]) : "") + this._kept(r.kept);
    },

    _stateText: function (s) {
        var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode, lines = [];
        if (s.status === "scan" || s.status === "delete") {
            lines.push(T("free:running_" + s.status, [s.checked || 0, s.total || 0]));
        }
        if (s.status === "error") lines.push('<span style="color:#c00;">' + enc(SYNO.SDS.iCloudSync.errText(s.error_key, s.error_args, s.error)) + '</span>');
        if (s.scan) {
            lines.push("<b>" + T("free:found", [s.scan.count, SYNO.SDS.iCloudSync.Drive.fmtSize(s.scan.size), s.scan.library]) + "</b> " +
                enc(SYNO.SDS.iCloudSync.fmtDate(s.scan.at)) + this._kept(s.scan.kept));
        }
        if (s.last) lines.push(this._resultText(s.last));
        if (s.auto) lines.push(T("free:last_auto") + " " + (s.auto.error
            ? '<span style="color:#c00;">' + enc(SYNO.SDS.iCloudSync.errText(s.auto.error_key, s.auto.error_args, s.auto.error)) + '</span>' : this._resultText(s.auto)));
        return lines.join("<br>");
    },

    _scan: function () {
        var T = SYNO.SDS.iCloudSync._T, self = this, rules = this._rules();
        var go = function () { self._request({ action: "scan", rules: Ext.encode(rules) }); };
        if (!(this.data.auto && !this._same())) { go(); return; }
        SYNO.SDS.iCloudSync._showDialog({
            title: T("free:btn_scan"), msg: T("free:confirm_auto_off"), level: "question",
            buttons: [{ text: T("common:cancel"), choice: "cancel" }, { text: T("free:btn_scan"), primary: true, choice: "ok" }],
            onClick: function (choice) { if (choice === "ok") go(); }
        });
    },

    _delete: function () {
        var T = SYNO.SDS.iCloudSync._T, self = this, scan = this.data.state.scan;
        SYNO.SDS.iCloudSync._showDialog({
            title: T("free:confirm_title", [scan.count]),
            msg: T("free:confirm", [scan.count, SYNO.SDS.iCloudSync.Drive.fmtSize(scan.size)]),
            level: "warning", width: 540, height: 300,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: T("free:btn_delete_n", [scan.count]), danger: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice === "ok") self._request({ action: "delete", scan: scan.at, count: scan.count });
            }
        });
    },

    _setAuto: function (on) {
        var T = SYNO.SDS.iCloudSync._T, self = this;
        if (this._applying || !this.data) return;
        if (!on) { this._request({ action: "auto", enabled: "false" }); return; }
        var back = function () { self._apply(self.data); };
        if (!this.data.scan_valid || !this.data.rules.days) {
            back();
            SYNO.SDS.iCloudSync._showMsg(T("free:tab"), T(this.data.rules.days ? "free:auto_scan_first" : "free:auto_needs_days"), "info");
            return;
        }
        SYNO.SDS.iCloudSync._showDialog({
            title: T("free:confirm_auto_title"),
            msg: T("free:confirm_auto", [this.data.state.scan.count]),
            level: "warning", width: 540, height: 300,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: T("free:btn_auto"), danger: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice === "ok") self._request({ action: "auto", enabled: "true" });
                else back();
            }
        });
    },

    _chooseAlbums: function () {
        var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode, self = this, accountId = this.accountId;
        if (!this.data || this._busy()) return;
        this.appWin.apiRequest("free_icloud", { action: "albums", account_id: accountId }, function (success, data, errMsg) {
            if (accountId !== self.accountId) return;
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), enc(errMsg || ""), "error");
                return;
            }
            // Those that are gone in iCloud can only be removed here
            var known = data.albums.map(function (a) { return a[0]; });
            var list = data.albums.concat(Object.keys(self.albums).filter(function (k) { return known.indexOf(k) < 0; })
                .map(function (k) { return [k, self.albums[k]]; }));
            var html = list.map(function (a, i) {
                return '<label style="display:block;padding:3px 0;"><input type="checkbox" class="ics-free-album" value="' + i + '"' +
                    (self.albums[a[0]] ? " checked" : "") + '> ' + enc(a[1]) + '</label>';
            }).join("");
            var win = SYNO.SDS.iCloudSync._showDialog({
                title: T("free:albums_title"), level: "question", width: 480, height: 440,
                msg: '<div style="height: 300px; overflow: auto;">' + (html || T("free:no_albums")) + '</div>',
                buttons: [{ text: T("common:cancel"), choice: "cancel" }, { text: T("common:ok"), primary: true, choice: "ok" }],
                onClick: function (choice) {
                    if (choice !== "ok") return;
                    self.albums = {};
                    list.forEach(function (a, i) { if (ticked[i]) self.albums[a[0]] = a[1]; });
                    self._buttons();
                }
            });
            // The window is closed before onClick
            var ticked = list.map(function (a) { return !!self.albums[a[0]]; });
            win.body.on("change", function (e, el) { ticked[parseInt(el.value, 10)] = el.checked; }, null,
                { delegate: "input.ics-free-album" });
        }, 60000);
    },

    _showList: function (offset) {
        var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode, self = this;
        this.appWin.apiRequest("free_icloud", { action: "list", account_id: this.accountId, offset: offset }, function (success, data, errMsg) {
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), enc(errMsg || ""), "error");
                return;
            }
            var rows = data.photos.map(function (p) {
                return '<tr><td style="padding:2px 12px 2px 0;">' + enc(p.name) + '</td><td style="padding:2px 12px 2px 0;">' +
                    SYNO.SDS.iCloudSync.fmtDate(p.date / 1000) + '</td><td style="text-align:right;">' +
                    SYNO.SDS.iCloudSync.Drive.fmtSize(p.size) + '</td></tr>';
            }).join("");
            var end = offset + data.photos.length, buttons = [{ text: T("common:ok"), primary: true, choice: "ok" }];
            if (end < data.total) buttons.unshift({ text: T("free:btn_more"), choice: "more" });
            SYNO.SDS.iCloudSync._showDialog({
                title: T("free:list_title", [data.photos.length ? offset + 1 : 0, end, data.total]), level: "info", width: 620, height: 460,
                msg: '<div style="height: 320px; overflow: auto;"><table>' + rows + '</table></div>',
                buttons: buttons,
                onClick: function (choice) { if (choice === "more") self._showList(end); }
            });
        });
    }
});

// --- iCloud Drive: shared helpers ---
SYNO.SDS.iCloudSync.Drive = {
    ROOT: "FOLDER::com.apple.CloudDocs::root",

    fmtSize: function (b) {
        if (!b) return "0 KB";
        if (b < 1048576) return Math.max(1, Math.round(b / 1024)) + " KB";
        if (b < 1073741824) return (b / 1048576).toFixed(1) + " MB";
        return (b / 1073741824).toFixed(2) + " GB";
    },

    // File Station's own type icons (16 px), misc.png for unknown types
    FILE_ICONS: " 3fr 3g2 3gp 7z aac ac3 acc accdb accde accdr accdt actproj ad ade adn adp ai aif aiff akp amr ape applescript arw as asax asc ascx asf asm asmx asp aspx asr audio avi bin bkpi bmp bz2 c cc cda code cpp cr2 crw cs css cxx daa dat dcr divx dng doc docx dts dvr-ms erf exe f4v fla flac flv gif gz heic heif htm html ico ifo image img indd iso jpe jpeg jpg js jsx k25 kdc key m1v m2t m2ts m2v m3u m4a m4b m4v maf mam maq mar mat mda mdb mde mdf mdn mds mdt mdw mef mhtml mid misc mka mkv mos mov mp2 mp3 mp4 mpc mpe mpeg mpeg1 mpeg2 mpeg4 mpg mrw mts nef nrg numbers odoc ogg ogv orf osheet oslides otf pages pcm pdf pef php png pps ppsx ppt pptx psd ptx qt ra raf rar raw rm rmvb rtf rw2 sr2 srf swf tar tbz tgz tif tiff tp trp ts ttc ttf txt ufo video vob wav webm wma wmv wpl wri x3f xhtml xla xlam xlb xlc xld xlk xll xlm xls xlsb xlsm xlsx xlt xltm xlv xlw xml xvid zip ",
    fileIcon: function (name, folder) {
        var ext = folder ? "folder" : (/\.([^.\/]+)$/.exec(name || "") || [])[1];
        ext = (ext || "").toLowerCase();
        if (!folder && SYNO.SDS.iCloudSync.Drive.FILE_ICONS.indexOf(" " + ext + " ") < 0) ext = "misc";
        return '<img src="/webman/modules/FileBrowser/images/1x/files_ext/' + ext + '.png" ' +
            'style="width:16px;height:16px;vertical-align:middle;margin-right:6px;" />';
    },

    // All three Drive tabs of the current account
    tabs: function () {
        var out = [];
        Ext.ComponentMgr.all.each(function (c) {
            if (c.isDriveTab) out.push(c);
        });
        return out;
    }
};

// --- iCloud Drive › Status ---
Ext.define("SYNO.SDS.iCloudSync.DriveStatus", {
    extend: "Ext.Panel",
    isDriveTab: true,

    // Same look as the photo overview: a status card with the actions,
    // a details card below, on the light grey background
    constructor: function (config) {
        var self = this;
        this.accountId = null;
        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("tab:status"),
            border: false,
            autoScroll: true,
            bodyStyle: "background: #f5f8fb;",
            html: "",
            listeners: {
                activate: function () { if (self.accountId) self.refresh(); },
                deactivate: function () { self._stopPolling(); },
                destroy: function () { self._stopPolling(); }
            }
        }, config);
        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
        SYNO.SDS.iCloudSync._bindActions(this, function (action) {
            if (!self.accountId) return;
            if (action === "start") self.start(false);
            else if (action === "stop") self.stop();
            else if (action === "confirm") self.confirmDeletes();
            else if (action === "release") self.releaseHold();
            else if (action === "space") self.confirmSpace();
            else if (action === "grant" && self._notWritable) {
                // Grants iCloudSync access (admins) or explains the way; the
                // sync then creates the folder itself
                SYNO.SDS.iCloudSync.ensureWritable(self.appWin, self._notWritable, function (ok) {
                    if (ok) self.start(false);
                });
            }
            else if (action === "folders") {
                SYNO.SDS.iCloudSync.Drive.tabs().forEach(function (t) {
                    if (t instanceof SYNO.SDS.iCloudSync.DriveFolders && t.ownerCt && t.ownerCt.setActiveTab) {
                        t.ownerCt.setActiveTab(t);
                    }
                });
            }
        });
    },

    loadAccount: function (accountData) {
        this.accountId = accountData.id;
        this._authenticated = accountData.status === "authenticated";
        if (this.isVisible()) this.refresh();
    },

    clearAccount: function () {
        this.accountId = null;
        this._stopPolling();
    },

    refresh: function () {
        var self = this, accountId = this.accountId;
        if (!accountId) return;
        this.appWin.apiRequest("drive", { action: "get", account_id: accountId }, function (success, data) {
            if (success && accountId === self.accountId) self._show(data);
        });
    },

    start: function (full) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        this.appWin.apiRequest("drive", { action: "start", account_id: this.accountId, full: full ? "1" : "" },
            function (success, data, errMsg) {
                if (!success) {
                    SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), Ext.util.Format.htmlEncode(errMsg || ""), "error");
                }
                self.refresh();
            });
    },

    stop: function () {
        var self = this;
        this.appWin.apiRequest("drive", { action: "stop", account_id: this.accountId }, function () { self.refresh(); });
    },

    // "Delete anyway" when only deletions wait, otherwise "Sync anyway"
    _confirmLabel: function () {
        var T = SYNO.SDS.iCloudSync._T;
        return (this._pendingChanges || this._pendingLocalChanges) ? T("drive:btn_confirm_changes") : T("drive:btn_confirm_deletes");
    },

    // After a stop for files that look encrypted: only once the user has
    // checked them (they are then let through once)
    releaseHold: function () {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        SYNO.SDS.iCloudSync._showDialog({
            title: T("drive:ransom_title"), msg: T("drive:confirm_release"),
            level: "warning", width: 560, height: 320,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: T("drive:btn_release"), primary: true, danger: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice !== "ok") return;
                self.appWin.apiRequest("drive", { action: "release_hold", account_id: self.accountId },
                    function () { self.refresh(); });
            }
        });
    },

    confirmDeletes: function () {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        SYNO.SDS.iCloudSync._showDialog({
            title: T("drive:confirm_deletes_title"),
            // One confirmation releases both directions
            msg: [this._pending ? T("drive:confirm_deletes", [this._pending]) : "",
                  this._pendingLocal ? T("drive:confirm_local_deletes", [this._pendingLocal]) : "",
                  this._pendingChanges ? T("drive:confirm_changes", [this._pendingChanges]) : "",
                  this._pendingLocalChanges ? T("drive:confirm_local_changes", [this._pendingLocalChanges]) : ""]
                .filter(Boolean).join("<br><br>"),
            level: "warning", width: 540, height: 300,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: this._confirmLabel(), primary: true, danger: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice !== "ok") return;
                self.appWin.apiRequest("drive", { action: "confirm_deletes", account_id: self.accountId },
                    function () { self.refresh(); });
            }
        });
    },

    confirmSpace: function () {
        var self = this, T = SYNO.SDS.iCloudSync._T, D = SYNO.SDS.iCloudSync.Drive, sp = this._space || {};
        SYNO.SDS.iCloudSync._showDialog({
            title: T("drive:space_title"),
            msg: T("drive:confirm_space", [D.fmtSize(sp.need), D.fmtSize(sp.free)]),
            level: "warning", width: 520, height: 240,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: T("drive:btn_space_continue"), primary: true, danger: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice !== "ok") return;
                self.appWin.apiRequest("drive", { action: "confirm_space", account_id: self.accountId },
                    function () { self.refresh(); });
            }
        });
    },

    _btn: function (action, label, cls, disabled) {
        return '<a href="#" class="ics-ov-action-btn ' + (cls || "") + (disabled ? " ics-btn-disabled" : "") +
            ' ics-act" data-ics="' + action + '" style="margin-right: 8px;">' +
            label + '</a>';
    },

    _show: function (data) {
        var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode, D = SYNO.SDS.iCloudSync.Drive;
        var p = data.progress || {}, st = data.stats || {}, s = data.settings || {};
        var running = p.status === "syncing" || p.status === "starting";
        var ready = !!(s.target_dir && this._authenticated);
        // Status card like the photo page: status line + next check when
        // idle, progress bar and stop button while a sync runs
        var icon, title, sub = [], btns = [], bar = "";
        this._pending = st.pending_deletes || p.pending_deletes || 0;
        this._pendingLocal = st.pending_local_deletes || p.pending_local_deletes || 0;
        this._pendingChanges = st.pending_changes || p.pending_changes || 0;
        this._pendingLocalChanges = st.pending_local_changes || p.pending_local_changes || 0;
        var hold = st.ransom_hold;
        this._space = st.space_short || null;

        if (hold && !running) {
            // Stopped for files that look encrypted: nothing syncs until checked
            icon = "ics-icon-err"; title = T("drive:ransom_title");
            sub.push('<span style="color:#d0021b;">' + T(hold.direction === "nas" ? "drive:ransom_text_nas" : "drive:ransom_text_icloud") + "</span>");
            sub.push(enc((hold.files || []).slice(0, 5).join(", ")) + ((hold.files || []).length > 5 ? " \u2026" : ""));
            btns.push(this._btn("release", T("drive:btn_release"), "ics-btn-red"));
        } else if (!s.target_dir) {
            icon = "ics-icon-idle"; title = T("drive:status_never");
            sub.push(T("drive:status_no_target"));
        } else if (running) {
            icon = "ics-icon-syncing"; title = T("overview:status_syncing");
            if (p.status === "starting") {
                bar = SYNO.SDS.iCloudSync.progressHtml(0, T("overview:status_starting"));
            } else if (p.phase === "move" && p.files_total) {
                var mpct = p.bytes_total ? Math.min(100, Math.round((p.bytes_done || 0) * 100 / p.bytes_total))
                                         : Math.round((p.files_done || 0) * 100 / p.files_total);
                bar = SYNO.SDS.iCloudSync.progressHtml(mpct, mpct + "% — " + T("drive:phase_move",
                    [p.files_done || 0, p.files_total]) + (p.current ? "<br>" + enc(p.current) : ""));
            } else if (p.phase === "upload" && p.upload_total) {
                var upct = Math.min(100, Math.round((p.uploaded || 0) * 100 / p.upload_total));
                bar = SYNO.SDS.iCloudSync.progressHtml(upct, upct + "% — " + T("drive:phase_upload",
                    [p.uploaded || 0, p.upload_total]) + (p.current ? "<br>" + enc(p.current) : ""));
            } else if (p.phase === "download" && p.files_total) {
                var pct = p.bytes_total ? Math.min(100, Math.round((p.bytes_done || 0) * 100 / p.bytes_total))
                                        : Math.round((p.files_done || 0) * 100 / p.files_total);
                bar = SYNO.SDS.iCloudSync.progressHtml(pct, pct + "% — " + T("drive:phase_download",
                    [p.files_done || 0, p.files_total, D.fmtSize(p.bytes_done), D.fmtSize(p.bytes_total)]) +
                    (p.current ? "<br>" + enc(p.current) : ""));
            } else {
                bar = SYNO.SDS.iCloudSync.progressHtml(0, T("drive:phase_scan", [p.folders_scanned || 0]));
            }
            btns.push(this._btn("stop", T("overview:btn_stop_sync"), "ics-btn-red"));
        } else if (p.status === "error") {
            icon = "ics-icon-err"; title = T("drive:status_error_title");
            // The package may not write to the target yet (e.g. the default
            // home/iCloud/Drive): offer to grant it with the user's session
            this._notWritable = p.error_key === "target_not_writable" ? s.target_dir : null;
            sub.push(enc(SYNO.SDS.iCloudSync.errText(p.error_key, p.error_args, p.error)));
            if (this._notWritable) btns.push(this._btn("grant", T("drive:btn_grant"), "ics-btn-blue"));
        } else if (p.finished_at) {
            icon = (p.failed || this._pending || this._pendingLocal || this._pendingChanges || this._pendingLocalChanges || this._space)
                ? "ics-icon-warn" : "ics-icon-ok";
            title = this._space ? T("drive:space_title") : T("overview:status_uptodate");
            sub.push(T("overview:status_connected"));
        } else {
            icon = "ics-icon-idle"; title = T("drive:status_never");
            sub.push(T("drive:hint_first_run"));
        }
        if (!running && data.next_check) {
            sub.push('<span style="color:#888;font-size:12px;">' + T("drive:label_next_check") + " " +
                enc(SYNO.SDS.iCloudSync.whenText(data.next_check)) + "</span>");
        }
        if (this._pending) {
            sub.push('<span style="color:#b8860b;">' + T("drive:pending_deletes", [this._pending]) + "</span>");
        }
        if (this._pendingLocal) {
            sub.push('<span style="color:#b8860b;">' + T("drive:pending_local_deletes", [this._pendingLocal]) + "</span>");
        }
        if (this._pendingChanges) {
            sub.push('<span style="color:#b8860b;">' + T("drive:pending_changes", [this._pendingChanges]) + "</span>");
        }
        if (this._pendingLocalChanges) {
            sub.push('<span style="color:#b8860b;">' + T("drive:pending_local_changes", [this._pendingLocalChanges]) + "</span>");
        }
        if (p.unavailable && p.finished_at) {
            sub.push('<span style="color:#b8860b;">' + T("drive:unavailable_files", [p.unavailable]) + "</span>");
        }
        if (this._space) {
            sub.push('<span style="color:#d0021b;">' + T("drive:space_short",
                [D.fmtSize(this._space.need), D.fmtSize(this._space.free)]) + "</span>");
        }
        if (!running && !hold) {
            btns.push(this._btn("start", T("overview:btn_sync_now"), "ics-btn-blue", !ready));
            if (this._pending || this._pendingLocal || this._pendingChanges || this._pendingLocalChanges) {
                btns.push(this._btn("confirm", this._confirmLabel(), "ics-btn-red"));
            }
            if (this._space) {
                btns.push(this._btn("folders", T("drive:btn_space_folders"), ""));
                btns.push(this._btn("space", T("drive:btn_space_continue"), "ics-btn-red"));
            }
        }

        // Same rows, labels and order as the photo status page
        var poll = s.poll_minutes >= 60 ? T("drive:poll_hour")
            : s.poll_minutes === 1 ? T("drive:poll_minute") : T("drive:poll_minutes", [s.poll_minutes || 5]);
        var warnings = SYNO.SDS.iCloudSync.warnTexts(p).map(enc);
        if (p.failed || p.conflicts) warnings.unshift(T("drive:warn_issues", [p.failed || 0, p.conflicts || 0]));
        var rows = [
            [T("overview:label_synced"), (st.files || p.finished_at)
                ? T("drive:stats", [(st.files || 0).toLocaleString("de-DE"), (st.folders || 0).toLocaleString("de-DE")])
                : T("overview:not_yet_synced")],
            [T("overview:label_storage"), st.size ? D.fmtSize(st.size) : "—"],
            [T("overview:label_last_sync"), SYNO.SDS.iCloudSync.fmtDate(st.last_run || p.finished_at)],
            [T("overview:label_check"), poll]
        ];
        if (warnings.length) {
            rows.push([T("overview:label_warnings"), '<span style="color:#b8860b;">' + warnings.join("<br>") + "</span>"]);
        }

        this.body.update('<div style="padding: 20px;">' +
            '<div class="ics-card" style="padding: 28px 32px;">' +
            '<div style="display: flex; align-items: center; gap: 20px;">' +
            '<div class="ics-status-icon ' + icon + '"></div>' +
            '<div style="flex: 1;">' +
            '<div class="ics-status-title">' + title + '</div>' +
            '<div class="ics-status-subtitle">' + sub.join("<br>") + '</div>' + bar +
            (btns.length ? '<div style="margin-top: 12px;">' + btns.join("") + '</div>' : "") +
            '</div></div></div>' +
            '<div class="ics-card"><div class="ics-card-title">' + T("common:details") + '</div>' +
            '<table class="ics-info-table">' +
            rows.map(function (r) { return "<tr><td>" + r[0] + "</td><td>" + r[1] + "</td></tr>"; }).join("") +
            '</table></div></div>');

        D.tabs().forEach(function (t) { if (t.setSyncRunning) t.setSyncRunning(running); });
        this._stopPolling();
        if (running && this.isVisible()) {
            var self = this;
            this._pollTimer = setTimeout(function () { self.refresh(); }, 2000);
        }
    },

    _stopPolling: function () {
        if (this._pollTimer) {
            clearTimeout(this._pollTimer);
            this._pollTimer = null;
        }
    }
});

// --- iCloud Drive › Folders: tree with ticks (left), files (right) ---
Ext.define("SYNO.SDS.iCloudSync.DriveFolders", {
    extend: "Ext.Panel",
    isDriveTab: true,

    constructor: function (config) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        this.accountId = null;
        // Folder column: total size (default) or number of files, per browser
        try { this._showCount = localStorage.getItem("ics-drive-metric") === "files"; } catch (e) { this._showCount = false; }
        this._reset();

        this.treeStore = new Ext.data.JsonStore({ fields: ["id", "kind", "name", "depth", "files"], data: [] });
        this.tree = new Ext.grid.GridPanel({
            store: this.treeStore,
            cls: "ics-album-grid",
            hideHeaders: true,
            border: false,
            autoExpandColumn: "ics-drive-name",
            columns: [
                { id: "ics-sync-check", width: 30, renderer: function (v, meta, r) { return self._checkHtml(r); } },
                { id: "ics-drive-name", dataIndex: "name", renderer: function (v, meta, r) { return self._nameHtml(r); } }
            ],
            listeners: {
                cellclick: function (grid, row, col, e) {
                    var r = self.treeStore.getAt(row);
                    if (!r) return;
                    var kind = r.get("kind");
                    if (kind === "loading") return;
                    if (kind === "header") {
                        self._appsCollapsed = !self._appsCollapsed;
                        self._render();
                        return;
                    }
                    if (col === 0) {
                        self._toggle(r.get("id"));
                        return;
                    }
                    if (e.getTarget(".ics-drive-metric")) {
                        self._metricMenu(e.getXY());
                        return;
                    }
                    if (e.getTarget(".ics-library-arrow")) {
                        self._expand(r.get("id"));
                        return;
                    }
                    self._select(r.get("id"));
                }
            }
        });

        this.fileStore = new Ext.data.JsonStore({ fields: ["id", "kind", "zone", "parent", "name", "size", "modified", "state"], data: [] });
        // Folders stay above the files whichever column is sorted
        if (this.fileStore.createSortFunction) {
            var baseSort = this.fileStore.createSortFunction;
            this.fileStore.createSortFunction = function (field, dir) {
                var f = baseSort.call(this, field, dir);
                return function (a, b) {
                    return (a.get("kind") === "folder" ? 0 : 1) - (b.get("kind") === "folder" ? 0 : 1) || f(a, b);
                };
            };
        }
        // Subfolders above the files, like File Station (per browser, default on)
        try { this._showFolders = localStorage.getItem("ics-drive-subfolders") !== "off"; } catch (e) { this._showFolders = true; }
        this._basket = {};  // id -> {id, zone, name, modified, folder}
        this.fileGrid = new Ext.grid.GridPanel({
            cls: "ics-drive-files",
            store: this.fileStore,
            border: false,
            autoExpandColumn: "ics-drive-file",
            viewConfig: { emptyText: '<div style="padding: 20px; color: #999;">' + T("drive:no_files") + '</div>', deferEmptyText: false },
            columns: [
                { id: "ics-drive-fcheck", width: 34, menuDisabled: true,
                  renderer: function (v, meta, r) {
                      if (r.get("kind") === "folder") return self._checkHtml(r);
                      return '<div class="' + (self._fileOn(r) ? "syno-ux-checkbox-checked" : "syno-ux-checkbox") +
                          '" style="width: 16px; height: 16px; margin: 2px auto 0;"></div>';
                  } },
                { id: "ics-drive-file", header: T("drive:col_name"), dataIndex: "name", sortable: true,
                  renderer: function (v, meta, r) { return self._fileNameHtml(r); } },
                { header: T("drive:col_size"), dataIndex: "size", width: 90, sortable: true, align: "right",
                  renderer: function (v, meta, r) {
                      return r.get("kind") === "folder" && !v ? "" : SYNO.SDS.iCloudSync.Drive.fmtSize(v);
                  } },
                { header: T("drive:col_modified"), dataIndex: "modified", width: 150, sortable: true,
                  renderer: function (v) { return v ? SYNO.SDS.iCloudSync.fmtDate(Date.parse(v) / 1000) : ""; } },
                { header: T("drive:col_state") +
                      '<span class="ics-files-more" title="' + T("drive:metric_toggle") + '" style="float:right;cursor:pointer;' +
                      'display:inline-block;width:12px;height:16px;background:url(/scripts/ext-3/ux/images/1x/grid_bt_more.png) no-repeat 0 -4px;"></span>',
                  dataIndex: "state", width: 130, menuDisabled: true,
                  renderer: function (v, meta, r) {
                      if (r.get("kind") === "folder") return "";
                      var c = { synced: "#4caf50", pending: "#057feb", off: "#999", unavailable: "#b8860b" }[v] || "#999";
                      return '<span style="color:' + c + ';"' + (v === "unavailable" ? ' title="' + T("drive:file_unavailable_tip") + '"' : "") +
                          '>' + T("drive:file_" + v) + '</span>';
                  } }
            ],
            // Ctrl/Shift for several files; double-click downloads a file
            // or opens a folder
            sm: new Ext.grid.RowSelectionModel({ singleSelect: false }),
            listeners: {
                headerclick: function (grid, col, e) {
                    if (e.getTarget(".ics-files-more")) {
                        e.stopEvent();
                        self._filesViewMenu(e.getXY());
                        return false;
                    }
                },
                cellclick: function (grid, row, col) {
                    var r = self.fileStore.getAt(row);
                    if (col !== 0 || !r) return;
                    if (r.get("kind") === "folder") self._toggle(r.get("id"));
                    else self._toggleFile(r);
                },
                rowdblclick: function (grid, row) {
                    var r = self.fileStore.getAt(row);
                    if (r.get("kind") === "folder") self._open(r.get("id"));
                    else self._download([r]);
                },
                rowcontextmenu: function (grid, row, e) {
                    e.stopEvent();
                    var sm = grid.getSelectionModel();
                    if (!sm.isSelected(row)) sm.selectRow(row);
                    self._fileMenu(e.getXY());
                }
            }
        });
        // Download list across folders, like the photo export list
        this.basketBtn = new SYNO.ux.Button({ text: T("drive:btn_basket", [0]), disabled: true,
            handler: function () { self._downloadBasket(); } });
        this.basketClearBtn = new SYNO.ux.Button({ text: T("drive:btn_basket_clear"), disabled: true,
            handler: function () { self._basket = {}; self._updateBasket(); } });
        this.filePanel = new Ext.Panel({
            region: "center", layout: "fit", border: false,
            tbar: [this.basketBtn, { xtype: "tbspacer", width: 6 }, this.basketClearBtn],
            items: [this.fileGrid]
        });

        var cfg = Ext.apply({
            title: T("drive:tab_folders"),
            layout: "vbox",
            layoutConfig: { align: "stretch" },
            border: false,
            items: [{
                xtype: "panel", flex: 1, layout: "border", border: false,
                items: [{ region: "west", width: 320, split: true, layout: "fit", border: false, items: [this.tree] },
                        this.filePanel]
            }],
            listeners: { activate: function () { if (self.accountId && !self._loaded) self.reload(); } }
        }, config);
        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    _reset: function () {
        var ROOT = SYNO.SDS.iCloudSync.Drive.ROOT;
        // id -> {name, type, parent, files, children: [ids] | null (not loaded), expanded}
        this._nodes = {};
        this._nodes[ROOT] = { name: SYNO.SDS.iCloudSync._T("drive:tab"), type: "ROOT", parent: null,
                              files: 0, children: null, expanded: true };
        this._root = true;
        this._marks = {};
        this._files = {};  // file ticks that differ from their folder
        this._loaded = false;
        this._appsCollapsed = false;
        this._selected = null;
    },

    loadAccount: function (accountData) {
        this.accountId = accountData.id;
        this._authenticated = accountData.status === "authenticated";
        this._reset();
        this._basket = {};  // files of another account
        this._updateBasket();
        this.treeStore.loadData([]);
        this.fileStore.loadData([]);
        if (this.isVisible()) this.reload();
    },

    clearAccount: function () {
        this.accountId = null;
    },

    reload: function () {
        var self = this, accountId = this.accountId, ROOT = SYNO.SDS.iCloudSync.Drive.ROOT;
        if (!accountId) return;
        this._loaded = true;
        this.appWin.apiRequest("drive", { action: "get", account_id: accountId }, function (success, data) {
            if (!success || accountId !== self.accountId) return;
            var s = data.settings || {};
            self._root = s.root !== false;
            self._marks = s.marks || {};
            self._files = s.files || {};
            if (!self._authenticated) {
                self.treeStore.loadData([{ id: "", kind: "loading", name: SYNO.SDS.iCloudSync._T("drive:folders_need_login"), depth: 0 }]);
                return;
            }
            self._select(ROOT);  // loads the root and shows its files
        });
    },

    // Fetch one folder: its subfolders go into the tree, its files are
    // returned to `cb` (used for the file list)
    _load: function (id, cb) {
        var self = this, accountId = this.accountId, node = this._nodes[id];
        node.loading = true;
        this._render();
        this.appWin.apiRequest("drive", { action: "list", account_id: accountId, parent: id }, function (success, data, errMsg) {
            node.loading = false;
            if (accountId !== self.accountId) return;
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(SYNO.SDS.iCloudSync._T("overview:status_error"), Ext.util.Format.htmlEncode(errMsg || ""), "error");
                self._render();
                if (cb) cb(null);  // lets the file list leave its loading state
                return;
            }
            node.children = [];
            (data.folders || []).forEach(function (f) {
                var old = self._nodes[f.id] || {};
                // App folders come without counts: keep what app_info found
                var known = f.subfolders === null && old.subfolders !== undefined && old.subfolders !== null;
                self._nodes[f.id] = { name: f.name, type: f.type, parent: id, icon: f.icon,
                                      files: known ? old.files : f.files,
                                      size: f.size !== null && f.size !== undefined ? f.size : old.size,
                                      subfolders: known ? old.subfolders : f.subfolders,
                                      children: old.children || null, expanded: !!old.expanded,
                                      fileCache: old.fileCache };
                node.children.push(f.id);
            });
            self._render();
            self._appInfo(id);
            if (cb) cb((data.files || []).map(function (f) { f.parent = id; return f; }));
        }, 120000);
    },

    // Subfolder flag and file count of app folders, fetched after their
    // parent is shown so the listing itself is not held up
    _appInfo: function (id) {
        var self = this, accountId = this.accountId, nodes = this._nodes;
        var ids = (nodes[id].children || []).filter(function (c) {
            return nodes[c].subfolders === null && !nodes[c].infoAsked;
        });
        if (!ids.length) return;
        ids.forEach(function (c) { nodes[c].infoAsked = true; });
        this.appWin.apiRequest("drive", { action: "app_info", account_id: accountId, ids: Ext.encode(ids) },
            function (success, data) {
                if (!success || accountId !== self.accountId) return;
                Ext.iterate(data.folders || {}, function (fid, info) {
                    var n = self._nodes[fid];
                    if (!n) return;
                    n.subfolders = info.subfolders;
                    if (info.files !== null) n.files = info.files;
                    if (info.size !== null && info.size !== undefined) n.size = info.size;
                });
                self._render();
            }, 120000);
    },

    _expand: function (id) {
        var node = this._nodes[id];
        node.expanded = !node.expanded;
        if (node.expanded && node.children === null) this._load(id);
        else this._render();
    },

    // While a folder is fetched (can take a while) the empty list says so,
    // instead of "No files", which looked like an empty folder
    // File list rows: the folder's subfolders (if shown) above its files
    _fileRows: function (id, files) {
        var self = this, rows = [], node = this._nodes[id];
        if (this._showFolders && node && node.children) {
            node.children.forEach(function (c) {
                var n = self._nodes[c];
                rows.push({ id: c, kind: "folder", parent: id, name: n.name, size: n.size || 0, modified: "", state: "" });
            });
        }
        (files || []).forEach(function (f) { rows.push(Ext.apply({ kind: "file" }, f)); });
        return rows;
    },

    _fileNameHtml: function (r) {
        var enc = Ext.util.Format.htmlEncode;
        if (r.get("kind") !== "folder") return SYNO.SDS.iCloudSync.Drive.fileIcon(r.get("name")) + enc(r.get("name"));
        var n = this._nodes[r.get("id")] || {};
        var icon = n.icon ? '<img src="' + SYNO.SDS.iCloudSync.apiUrl("method=drive_icon&account_id=" +
                encodeURIComponent(this.accountId) + "&key=" + encodeURIComponent(n.icon)) +
                '" style="width:16px;height:16px;vertical-align:middle;margin-right:4px;border-radius:3px;" />'
            : SYNO.SDS.iCloudSync.Drive.fileIcon("", true);
        return icon + enc(r.get("name"));
    },

    // Double-click on a folder in the file list: show it in the tree too
    _open: function (id) {
        var n = this._nodes[id];
        if (!n) return;
        if (this._nodes[n.parent]) this._nodes[n.parent].expanded = true;
        this._select(id);
        this._render();
    },

    _filesViewMenu: function (xy) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        if (this._fvMenu) this._fvMenu.destroy();
        this._fvMenu = new SYNO.ux.Menu({ items: [
            { text: T("drive:show_subfolders"), checked: this._showFolders,
              handler: function () {
                  self._showFolders = !self._showFolders;
                  try { localStorage.setItem("ics-drive-subfolders", self._showFolders ? "on" : "off"); } catch (e) {}
                  var n = self._nodes[self._selected];
                  if (n) self.fileStore.loadData(self._fileRows(self._selected, n.fileCache || []));
              } }
        ]});
        this._fvMenu.showAt(xy);
    },

    _select: function (id) {
        var self = this, node = this._nodes[id], T = SYNO.SDS.iCloudSync._T;
        var view = this.fileGrid.getView();
        var note = function (html) {
            view.emptyText = '<div style="padding: 20px; color: #999;">' + html + '</div>';
        };
        this._selected = id;
        // A folder seen before shows at once and refreshes in the background
        if (node.fileCache) {
            note(T("drive:no_files"));
            this.fileStore.loadData(this._fileRows(id, node.fileCache));
        } else {
            note('<span class="ics-spinner"></span>' + T("drive:loading_files"));
            this.fileStore.loadData([]);
        }
        this._load(id, function (files) {
            if (self._selected !== id) return;  // another folder was clicked meanwhile
            if (files) node.fileCache = files;
            else if (node.fileCache) return;  // keep showing what we had
            note(T(files ? "drive:no_files" : "drive:load_failed"));
            self.fileStore.loadData(self._fileRows(id, files || []));
        });
        if (node.children !== null) this._render();
    },

    // --- file downloads ---

    // What the folder column shows: total size or number of files
    _metricMenu: function (xy) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        var pick = function (count) {
            self._showCount = count;
            try { localStorage.setItem("ics-drive-metric", count ? "files" : "size"); } catch (e) {}
            self._render();
        };
        if (this._mMenu) this._mMenu.destroy();
        this._mMenu = new SYNO.ux.Menu({ cls: "ics-radio-menu", items: [
            { text: T("drive:metric_size"), checked: !this._showCount, group: "ics-drive-metric",
              handler: function () { pick(false); } },
            { text: T("drive:metric_files"), checked: !!this._showCount, group: "ics-drive-metric",
              handler: function () { pick(true); } }
        ]});
        this._mMenu.showAt(xy);
    },

    _fileMenu: function (xy) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        // File operations only; folders are opened or ticked
        var recs = this.fileGrid.getSelectionModel().getSelections().filter(function (r) {
            return r.get("kind") !== "folder";
        });
        if (!recs.length) return;
        if (this._menu) this._menu.destroy();
        // DSM styles its own menu class; a plain Ext menu renders unstyled
        var one = recs.length === 1;
        this._menu = new SYNO.ux.Menu({ items: [
            { text: one ? T("drive:menu_download") : T("drive:menu_download_zip", [recs.length]),
              handler: function () { self._download(recs); } },
            { text: one ? T("drive:menu_add_basket") : T("drive:menu_add_basket_n", [recs.length]),
              handler: function () { self._addToBasket(recs); } },
            "-",
            { text: T("drive:menu_rename"), disabled: !one,
              handler: function () { self._rename(recs[0]); } },
            { text: T("drive:menu_show_nas"), disabled: !one || recs[0].get("state") !== "synced",
              handler: function () { self._showOnNas(recs[0]); } },
            "-",
            { text: one ? T("drive:menu_trash") : T("drive:menu_trash_n", [recs.length]),
              handler: function () { self._trash(recs); } },
            "-",
            { text: T("drive:menu_select_all"),
              handler: function () {
                  var sm = self.fileGrid.getSelectionModel();
                  sm.clearSelections();
                  self.fileStore.each(function (r, i) { if (r.get("kind") !== "folder") sm.selectRow(i, true); });
              } }
        ]});
        this._menu.showAt(xy);
    },

    // Folder path below the root, for the download list's ZIP layout
    _folderPath: function (id) {
        var parts = [], n = this._nodes[id];
        while (n && n.type !== "ROOT") {
            parts.unshift(n.name);
            n = this._nodes[n.parent];
        }
        return parts.join("/");
    },

    _addToBasket: function (recs) {
        var self = this;
        recs.forEach(function (r) {
            self._basket[r.get("id")] = { id: r.get("id"), zone: r.get("zone"), name: r.get("name"),
                                          modified: r.get("modified"), folder: self._folderPath(r.get("parent")) };
        });
        this._updateBasket();
    },

    _updateBasket: function () {
        var n = Object.keys(this._basket).length;
        this.basketBtn.setText(SYNO.SDS.iCloudSync._T("drive:btn_basket", [n]));
        this.basketBtn.setDisabled(!n);
        this.basketClearBtn.setDisabled(!n);
    },

    _downloadBasket: function () {
        var self = this, items = Object.keys(this._basket).map(function (k) { return self._basket[k]; });
        if (items.length) this._zip(items, "iCloud Drive.zip");
    },

    _rename: function (r) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        SYNO.SDS.iCloudSync._prompt({ title: T("drive:menu_rename"), label: T("drive:rename_label"),
                                      value: r.get("name"), okText: T("drive:menu_rename") }, function (name) {
            if (name === r.get("name")) return;
            self.appWin.apiRequest("drive", { action: "rename", account_id: self.accountId,
                                              id: r.get("id"), parent: r.get("parent"), name: name },
                function (success, data, errMsg) {
                    if (!success) {
                        SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), Ext.util.Format.htmlEncode(errMsg || ""), "error");
                        return;
                    }
                    self._refreshFiles();
                });
        });
    },

    // Deleting in iCloud removes the file on all devices: always confirm
    _trash: function (recs) {
        var self = this, T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode;
        var what = recs.length === 1 ? "<b>" + enc(recs[0].get("name")) + "</b>" : recs.length;
        SYNO.SDS.iCloudSync._showDialog({
            title: T("drive:trash_title"),
            msg: T(recs.length === 1 ? "drive:trash_confirm" : "drive:trash_confirm_n", [what]),
            level: "warning", width: 520, height: 260,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: T("drive:btn_trash"), primary: true, danger: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice !== "ok") return;
                self.appWin.apiRequest("drive", { action: "trash", account_id: self.accountId,
                    items: Ext.encode(recs.map(function (r) { return { id: r.get("id"), parent: r.get("parent") }; })) },
                    function (success, data, errMsg) {
                        if (!success) {
                            SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), enc(errMsg || ""), "error");
                            return;
                        }
                        recs.forEach(function (r) { delete self._basket[r.get("id")]; });
                        self._updateBasket();
                        self._refreshFiles();
                    });
            }
        });
    },

    _showOnNas: function (r) {
        var T = SYNO.SDS.iCloudSync._T;
        this.appWin.apiRequest("drive", { action: "local_path", account_id: this.accountId, id: r.get("id") },
            function (success, data, errMsg) {
                if (!success) {
                    SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), Ext.util.Format.htmlEncode(errMsg || ""), "error");
                    return;
                }
                SYNO.SDS.AppLaunch("SYNO.SDS.App.FileStation3.Instance", { openfile: data.path, folder_path: data.folder });
            });
    },

    // Reload the current folder after a change (its cache is stale)
    _refreshFiles: function () {
        var n = this._nodes[this._selected];
        if (n) delete n.fileCache;
        if (this._selected) this._select(this._selected);
    },

    // One file streams straight from iCloud; several become a ZIP that is
    // built while it downloads (api.cgi drive_file / drive_zip)
    _download: function (recs) {
        recs = (recs || []).filter(function (r) { return r && r.get("id"); });
        if (!recs.length) return;
        if (recs.length === 1) {
            var r = recs[0];
            var a = document.createElement("a");
            a.href = SYNO.SDS.iCloudSync.apiUrl("method=drive_file&account_id=" + encodeURIComponent(this.accountId) +
                "&id=" + encodeURIComponent(r.get("id")) + "&zone=" + encodeURIComponent(r.get("zone") || "") +
                "&name=" + encodeURIComponent(r.get("name")));
            a.style.display = "none";
            document.body.appendChild(a);
            a.click();
            setTimeout(function () { document.body.removeChild(a); }, 1000);
            return;
        }
        var folder = this._nodes[this._selected];
        this._zip(recs.map(function (r) {
            return { id: r.get("id"), zone: r.get("zone"), name: r.get("name"), modified: r.get("modified") };
        }), (folder && folder.type !== "ROOT" ? folder.name : "iCloud Drive") + ".zip");
    },

    // A form POST into a hidden frame: the browser saves the streamed ZIP
    // itself instead of collecting it in memory first. items: {id, zone,
    // name, modified[, folder]} — folder puts the file in that ZIP folder
    _zip: function (items, zipname) {
        var frame = document.getElementById("ics-download-frame");
        if (!frame) {
            frame = document.createElement("iframe");
            frame.id = frame.name = "ics-download-frame";
            frame.style.display = "none";
            document.body.appendChild(frame);
        }
        var form = document.createElement("form");
        form.method = "POST";
        form.target = frame.name;
        form.action = SYNO.SDS.iCloudSync.apiUrl("method=drive_zip");
        var fields = { account_id: this.accountId, zipname: zipname, items: Ext.encode(items) };
        Ext.iterate(fields, function (k, v) {
            var input = document.createElement("input");
            input.type = "hidden";
            input.name = k;
            input.value = v;
            form.appendChild(input);
        });
        document.body.appendChild(form);
        form.submit();
        setTimeout(function () { document.body.removeChild(form); }, 1000);
    },

    // --- selection model (see config_manager.get_drive_settings) ---

    _ancestors: function (id) {
        var out = [], p = this._nodes[id] && this._nodes[id].parent, ROOT = SYNO.SDS.iCloudSync.Drive.ROOT;
        while (p && p !== ROOT) {
            out.unshift(p);
            p = this._nodes[p] && this._nodes[p].parent;
        }
        return out;
    },

    _on: function (id) {
        var ROOT = SYNO.SDS.iCloudSync.Drive.ROOT, guard = 0;
        while (id && guard++ < 200) {
            if (id === ROOT) return this._root;
            if (this._marks[id]) return !!this._marks[id].on;
            id = this._nodes[id] && this._nodes[id].parent;
        }
        return false;
    },

    // "all", "some" (subfolders differ) or "none"
    _checkState: function (id) {
        var on = this._on(id), self = this, ROOT = SYNO.SDS.iCloudSync.Drive.ROOT;
        var differs = Object.keys(this._marks).some(function (m) {
            var anc = self._marks[m].ancestors || [];
            return (id === ROOT || anc.indexOf(id) >= 0) && m !== id && !!self._marks[m].on !== on;
        }) || Object.keys(this._files).some(function (d) {
            // a file's ancestors include its own folder
            var anc = self._files[d].ancestors || [];
            return (id === ROOT || anc.indexOf(id) >= 0) && !!self._files[d].on !== on;
        });
        if (differs) return "some";
        return on ? "all" : "none";
    },

    _toggle: function (id) {
        var self = this, ROOT = SYNO.SDS.iCloudSync.Drive.ROOT;
        var state = this._checkState(id);
        var value = state !== "all";  // partial -> everything
        // A new tick replaces whatever was decided below it
        Object.keys(this._marks).forEach(function (m) {
            if (id === ROOT || (self._marks[m].ancestors || []).indexOf(id) >= 0) delete self._marks[m];
        });
        Object.keys(this._files).forEach(function (d) {
            if (id === ROOT || (self._files[d].ancestors || []).indexOf(id) >= 0) delete self._files[d];
        });
        if (id === ROOT) {
            this._root = value;
        } else {
            delete this._marks[id];
            if (this._on(this._nodes[id].parent) !== value) {
                this._marks[id] = { on: value, ancestors: this._ancestors(id) };
            }
        }
        this._render();
        this.fileGrid.getView().refresh();  // ticks of the subfolders shown there
        this._save();
    },

    // A single file: its own tick beats its folder's
    _fileOn: function (r) {
        var mark = this._files[r.get("id")];
        return mark ? !!mark.on : this._on(r.get("parent"));
    },

    _toggleFile: function (r) {
        var id = r.get("id"), parent = r.get("parent"), ROOT = SYNO.SDS.iCloudSync.Drive.ROOT;
        var value = !this._fileOn(r);
        delete this._files[id];
        if (this._on(parent) !== value) {
            this._files[id] = { on: value, parent: parent,
                                ancestors: parent === ROOT ? [] : this._ancestors(parent).concat([parent]) };
        }
        this._render();
        this.fileGrid.getView().refresh();
        this._save();
    },

    _save: function () {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        this.appWin.apiRequest("drive", {
            action: "set", account_id: this.accountId,
            settings: Ext.encode({ root: this._root, marks: this._marks, files: this._files })
        }, function (success, data, errMsg) {
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"),
                    Ext.util.Format.htmlEncode(errMsg || T("settings:error_save_failed")), "error");
                self.reload();
                return;
            }
            // file states depend on the selection
            if (self._selected) self._select(self._selected);
        });
    },

    // --- rendering ---

    _render: function () {
        var rows = [], self = this, ROOT = SYNO.SDS.iCloudSync.Drive.ROOT;
        var walk = function (id, depth) {
            var n = self._nodes[id];
            rows.push({ id: id, kind: "folder", name: n.name, depth: depth, files: n.files });
            if (!n.expanded) return;
            if (n.loading && n.children === null) {
                rows.push({ id: "", kind: "loading", name: SYNO.SDS.iCloudSync._T("common:loading"), depth: depth + 1 });
                return;
            }
            (n.children || []).forEach(function (c) {
                if (id === ROOT && self._nodes[c].type === "APP_LIBRARY") return;
                walk(c, depth + 1);
            });
        };
        walk(ROOT, 0);
        var apps = (this._nodes[ROOT].children || []).filter(function (c) { return self._nodes[c].type === "APP_LIBRARY"; });
        if (apps.length) {
            rows.push({ id: "", kind: "header", name: SYNO.SDS.iCloudSync._T("drive:app_folders"), depth: 0 });
            if (!this._appsCollapsed) apps.forEach(function (c) { walk(c, 1); });
        }
        // loadData scrolls the tree to the top, and the clicked row's
        // deferred focus does again: keep the position, like the album
        // list (_refreshGrid, #54)
        var view = this.tree.getView();
        var scroller = view && view.scroller ? view.scroller.dom : null;
        var scrollTop = scroller ? scroller.scrollTop : 0;
        this.treeStore.loadData(rows);
        var idx = this.treeStore.findExact("id", this._selected || "");
        if (idx >= 0) this.tree.getSelectionModel().selectRow(idx);
        if (scroller) {
            scroller.scrollTop = scrollTop;
            setTimeout(function () { scroller.scrollTop = scrollTop; }, 50);
        }
    },

    _checkHtml: function (r) {
        if (r.get("kind") !== "folder") return "";
        var st = this._checkState(r.get("id"));
        var cls = st === "all" ? "syno-ux-checkbox-checked" : st === "some" ? "syno-ux-checkbox-indeterminate" : "syno-ux-checkbox";
        return '<div class="' + cls + '" style="width: 16px; height: 16px; margin: 2px auto 0;"></div>';
    },

    _nameHtml: function (r) {
        var enc = Ext.util.Format.htmlEncode, kind = r.get("kind");
        if (kind === "header") {
            return '<div style="font-weight: 600; font-size: 13px; padding: 2px 0;"><span class="ics-library-arrow' +
                (this._appsCollapsed ? " collapsed" : "") + '"></span>' +
                '<span class="ics-nav-ico ics-nav-ico-apps" style="display:inline-block;width:16px;height:16px;background-size:16px;vertical-align:middle;margin-right:4px;"></span>' +
                enc(r.get("name")) + '</div>';
        }
        // Top-level folders line up with the root, deeper levels indent from there
        var indent = "padding-left: " + (Math.max(0, r.get("depth") - 1) * 18) + "px;";
        if (kind === "loading") return '<span style="' + indent + 'color:#999;">' + enc(r.get("name")) + '</span>';
        var n = this._nodes[r.get("id")];
        var isRoot = n.type === "ROOT";
        // Chevron only where subfolders exist or might (not loaded, counts unknown)
        var arrow = (n.children === null ? n.subfolders !== false : n.children.length)
            ? '<span class="ics-library-arrow' + (n.expanded ? "" : " collapsed") + '" style="cursor:pointer;"></span>'
            : '<span style="display:inline-block;width:16px;"></span>';
        var icon = isRoot ? '<span class="ics-nav-ico ics-nav-ico-drive" style="display:inline-block;width:16px;height:16px;background-size:16px;vertical-align:middle;margin-right:4px;"></span>'
                          : n.icon ? '<img src="' + SYNO.SDS.iCloudSync.apiUrl("method=drive_icon&account_id=" +
                                encodeURIComponent(this.accountId) + "&key=" + encodeURIComponent(n.icon)) +
                                '" style="width:16px;height:16px;vertical-align:middle;margin-right:4px;border-radius:3px;" />'
                          : SYNO.SDS.iCloudSync.Drive.fileIcon("", true);
        // Total size of everything below (iCloud lists it with the folder) or
        // the number of files; the root row holds the switch between both
        var T = SYNO.SDS.iCloudSync._T, count;
        if (isRoot) {
            // Same "more" button DSM shows in grid headers
            count = '<span class="ics-drive-metric" title="' + T("drive:metric_toggle") + '" ' +
                'style="cursor:pointer;display:inline-block;width:12px;height:22px;vertical-align:top;margin-right:2px;' +
                'background:url(/scripts/ext-3/ux/images/1x/grid_bt_more.png) no-repeat 0 0;"></span>';
        } else if (this._showCount) {
            count = n.files ? Number(n.files).toLocaleString() : "";
        } else {
            count = n.size ? SYNO.SDS.iCloudSync.Drive.fmtSize(n.size) : "";
        }
        // Size first and floated, so a long name is cut off instead of
        // pushing it onto a second line
        return '<span style="float: right; color: #999; font-size: 12px; line-height: 22px; padding-left: 8px;">' + count + '</span>' +
            '<div style="' + indent + 'font-size: 13px; line-height: 22px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;' +
            (isRoot ? "font-weight:600;" : "") + '">' + arrow + icon + enc(r.get("name")) + '</div>';
    }
});

// --- iCloud Drive › Settings ---
Ext.define("SYNO.SDS.iCloudSync.DriveSettings", {
    extend: "Ext.Panel",
    isDriveTab: true,

    // part "target": target folder and what happens to local files (like
    // the photo "Target folder" tab); part "general": check interval
    constructor: function (config) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        this.accountId = null;
        this.part = config.part || "general";
        var isTarget = this.part === "target";
        this.saveBtn = new SYNO.ux.Button({ text: T("common:save"), btnStyle: "blue",
            handler: function () { self.save(); } });
        this.targetField = new SYNO.ux.TextFilter({ name: "drive_target", flex: 1,
            emptyText: T("drive:placeholder_target") });
        this.browseBtn = new SYNO.ux.Button({ text: T("settings:btn_browse"), margins: "0 0 0 8",
            handler: function () { self._chooseFolder(); } });
        var help = function (key) {
            return { xtype: "displayfield", hideLabel: true,
                value: '<div style="font-size: 11px; color: #888; margin: 2px 0 6px 145px;">' + T(key) + '</div>' };
        };
        this.form = new SYNO.ux.FormPanel({
            border: false, autoScroll: true,
            bodyStyle: "padding: 20px; background: #fff;",
            labelWidth: 140,
            defaults: { anchor: "100%" },
            items: isTarget ? [
                { xtype: "syno_fieldset", title: T("settings:section_target"), defaults: { anchor: "100%" }, items: [
                    { xtype: "container", fieldLabel: T("drive:label_target"), layout: "hbox",
                      layoutConfig: { align: "middle" }, height: 32, anchor: "-4",
                      items: [this.targetField, this.browseBtn] },
                    help("drive:help_target")
                ]},
                { xtype: "syno_fieldset", title: T("settings:section_files"), defaults: { anchor: "100%" }, items: [
                    { xtype: "syno_combobox", fieldLabel: T("drive:label_remote_delete"), name: "drive_remote_delete",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["trash", T("drive:remote_delete_trash")],
                          ["keep", T("drive:remote_delete_keep")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false, value: "trash" },
                    help("drive:help_remote_delete")
                ]}
            ] : [
                // Same sections, labels and order as the photo settings
                { xtype: "syno_fieldset", title: T("settings:section_general"), defaults: { anchor: "100%" }, items: [
                    { xtype: "syno_combobox", fieldLabel: T("settings:label_sync_interval"), name: "drive_poll",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          [1, T("drive:poll_minute")], [5, T("drive:poll_minutes", [5])],
                          [15, T("drive:poll_minutes", [15])], [30, T("drive:poll_minutes", [30])],
                          [60, T("drive:poll_hour")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false, value: 5 },
                    { xtype: "syno_combobox", fieldLabel: T("settings:label_parallel_downloads"), name: "drive_parallel",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          [1, T("settings:parallel_1")], [2, "2"], [4, T("settings:parallel_4")],
                          [6, "6"], [8, T("settings:parallel_8")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false, value: 4 },
                    { xtype: "syno_combobox", fieldLabel: T("drive:label_mode"), name: "drive_mode",
                      store: new Ext.data.ArrayStore({ fields: ["val", "label"], data: [
                          ["download", T("drive:mode_download")],
                          ["two_way", T("drive:mode_two_way")]
                      ]}),
                      displayField: "label", valueField: "val",
                      mode: "local", triggerAction: "all", editable: false, value: "download",
                      listeners: { select: function (c, rec) { self._modeUi(rec.get("val")); } } },
                    // Stage 3: off unless switched on here, only in two-way mode
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "drive_local_delete",
                      boxLabel: T("drive:checkbox_local_delete"), disabled: true,
                      listeners: { check: function (cb, on) { if (on) self._confirmLocalDelete(cb); } } },
                    { xtype: "syno_checkbox", fieldLabel: " ", labelSeparator: "", name: "drive_keep_versions",
                      boxLabel: T("drive:checkbox_keep_versions"), disabled: true, checked: true }
                ]},
                { xtype: "syno_fieldset", title: T("settings:section_maintenance"), items: [
                    { xtype: "container", layout: "hbox", style: "margin: 4px 0;", items: [
                        new SYNO.ux.Button({ text: T("settings:btn_reset_defaults"),
                                             handler: function () { self._resetDefaults(); } }),
                        { xtype: "box", width: 10 },
                        new SYNO.ux.Button({ text: T("settings:btn_reset_database"),
                                             handler: function () { self._resetDb(); } })
                    ]}
                ]}
            ]
        });
        var cfg = Ext.apply({
            title: T(isTarget ? "tab:folder" : "tab:settings"),
            layout: "fit",
            border: false,
            items: [this.form],
            fbar: { items: [this.saveBtn] },
            listeners: { activate: function () { if (self.accountId) self.load(); } }
        }, config);
        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    _field: function (name) {
        return this.form.getForm().findField(name);
    },

    // Maintenance, like the photo settings
    _resetDefaults: function () {
        this._maintenance("reset_defaults", SYNO.SDS.iCloudSync._T("settings:confirm_reset_defaults_title"),
            SYNO.SDS.iCloudSync._T("drive:confirm_reset_defaults"), SYNO.SDS.iCloudSync._T("settings:btn_reset_defaults"), SYNO.SDS.iCloudSync._T("settings:msg_reset_defaults_ok"));
    },

    _resetDb: function () {
        this._maintenance("reset_db", SYNO.SDS.iCloudSync._T("settings:confirm_reset_database_title"),
            SYNO.SDS.iCloudSync._T("drive:confirm_reset_db"), SYNO.SDS.iCloudSync._T("settings:btn_reset_database"), SYNO.SDS.iCloudSync._T("drive:msg_reset_db_ok"));
    },

    _maintenance: function (action, title, msg, btn, done) {
        var self = this, accountId = this.accountId;
        if (!accountId) return;
        SYNO.SDS.iCloudSync._showDialog({
            title: title, msg: msg, level: "question",
            buttons: [
                { text: SYNO.SDS.iCloudSync._T("common:cancel"), choice: "cancel" },
                { text: btn, primary: true, choice: "ok" }
            ],
            onClick: function (choice) {
                if (choice !== "ok") return;
                self.appWin.apiRequest("drive", { action: action, account_id: accountId }, function (success, data, errMsg) {
                    if (!success) {
                        SYNO.SDS.iCloudSync._showMsg(SYNO.SDS.iCloudSync._T("overview:status_error"),
                            Ext.util.Format.htmlEncode(errMsg || SYNO.SDS.iCloudSync._T("settings:msg_reset_failed")), "error");
                        return;
                    }
                    // Both settings tabs show parts of the Drive settings
                    SYNO.SDS.iCloudSync.Drive.tabs().forEach(function (t) {
                        if (t instanceof SYNO.SDS.iCloudSync.DriveSettings && t.accountId === accountId) t.load();
                    });
                    SYNO.SDS.iCloudSync._showMsg(title, done, "info");
                }, 120000);
            }
        });
    },

    loadAccount: function (accountData) {
        this.accountId = accountData.id;
        if (this.isVisible()) this.load();
    },

    clearAccount: function () {
        this.accountId = null;
    },

    load: function () {
        var self = this, accountId = this.accountId;
        this.appWin.apiRequest("drive", { action: "get", account_id: accountId }, function (success, data) {
            if (!success || accountId !== self.accountId) return;
            var s = data.settings || {};
            if (self.part === "target") {
                self.targetField.setValue(s.target_dir || "");
                self._field("drive_remote_delete").setValue(s.remote_delete || "trash");
            } else {
                self._field("drive_poll").setValue(s.poll_minutes || 5);
                self._field("drive_parallel").setValue(s.parallel || 4);
                self._field("drive_mode").setValue(s.mode || "download");
                self._savedMode = s.mode || "download";
                self._applying = true;
                self._field("drive_local_delete").setValue(s.local_delete === "trash");
                self._field("drive_keep_versions").setValue(s.keep_versions !== false);
                self._applying = false;
                self._modeUi(s.mode || "download");
            }
        });
    },

    // Deleting in iCloud only makes sense when NAS changes go to iCloud
    _modeUi: function (mode) {
        var cb = this._field("drive_local_delete"), kv = this._field("drive_keep_versions");
        if (cb) cb.setDisabled(mode !== "two_way");
        if (kv) kv.setDisabled(mode !== "two_way");
    },

    // The one step that removes files from iCloud: confirm when switched on
    _confirmLocalDelete: function (cb) {
        if (this._applying) return;
        var T = SYNO.SDS.iCloudSync._T;
        SYNO.SDS.iCloudSync._showDialog({
            title: T("drive:confirm_local_delete_title"), msg: T("drive:confirm_local_delete"),
            level: "warning", width: 540, height: 300,
            buttons: [
                { text: T("common:cancel"), choice: "cancel" },
                { text: T("drive:btn_local_delete"), primary: true, danger: true, choice: "ok" }
            ],
            onClick: function (choice) { if (choice !== "ok") cb.setValue(false); }
        });
    },

    // Each part sends only its own fields; the handler keeps the others
    save: function (confirmed, targetAction) {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        var values = this.part === "target"
            ? { target_dir: this.targetField.getValue(), remote_delete: this._field("drive_remote_delete").getValue() }
            : { poll_minutes: this._field("drive_poll").getValue(), parallel: this._field("drive_parallel").getValue(),
                mode: this._field("drive_mode").getValue(),
                local_delete: this._field("drive_local_delete").getValue() ? "trash" : "off",
                keep_versions: !!this._field("drive_keep_versions").getValue() };
        // From here on the app writes to iCloud Drive: confirm once
        if (values.mode === "two_way" && this._savedMode !== "two_way" && confirmed !== true) {
            SYNO.SDS.iCloudSync._showDialog({
                title: T("drive:confirm_two_way_title"), msg: T("drive:confirm_two_way"),
                level: "question", width: 540, height: 280,
                buttons: [
                    { text: T("common:cancel"), choice: "cancel" },
                    { text: T("drive:btn_two_way"), primary: true, choice: "ok" }
                ],
                onClick: function (choice) { if (choice === "ok") self.save(true); }
            });
            return;
        }
        this.saveBtn.setDisabled(true);
        var params = { action: "set", account_id: this.accountId, settings: Ext.encode(values) };
        if (targetAction) params.target_action = targetAction;
        this.appWin.apiRequest("drive", params, function (success, data, errMsg, errObj) {
            self.saveBtn.setDisabled(false);
            if (!success && errObj && errObj.target_dir_changed) {
                // Synced files in the old folder: move them or start over
                // (the same choice as for the photo target)
                var enc = Ext.util.Format.htmlEncode;
                SYNO.SDS.iCloudSync._showTargetMoveDialog(T("settings:dialog_change_target_dir"),
                    T("drive:msg_target_changed", [enc(errObj.old_target_dir || ""), enc(errObj.new_target_dir || ""),
                                                   (errObj.manifest_total || 0).toLocaleString("de-DE")]),
                    function (choice) { if (choice !== "cancel") self.save(true, choice); });
                return;
            }
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"),
                    Ext.util.Format.htmlEncode(errMsg || T("settings:error_save_failed")), "error");
                return;
            }
            if (values.mode) self._savedMode = values.mode;
            SYNO.SDS.iCloudSync._showMsg(T("drive:tab"), T("drive:msg_saved"), "info");
        });
    },

    _chooseFolder: function () {
        var self = this;
        try {
            var chooser = new SYNO.SDS.Utils.FileChooser.Chooser({
                owner: this.appWin,
                title: SYNO.SDS.iCloudSync._T("settings:chooser_title"),
                usage: { type: "chooseDir" },
                folderToolbar: true,
                listeners: {
                    choose: function (ch, path) {
                        var p = (path && path.path) ? path.path : (typeof path === "string" ? path : "");
                        if (p) {
                            SYNO.SDS.iCloudSync.realPath(p.charAt(0) === "/" ? p : "/" + p, function (real) {
                                self.targetField.setValue(real);
                                SYNO.SDS.iCloudSync.ensureWritable(self.appWin, real);
                            });
                        }
                        ch.close();
                    }
                }
            });
            chooser.open();
        } catch (e) {
            Ext.Msg.prompt(SYNO.SDS.iCloudSync._T("settings:prompt_title"),
                SYNO.SDS.iCloudSync._T("settings:prompt_instruction"), function (btn, text) {
                    if (btn === "ok" && text) self.targetField.setValue(text);
                }, this, false, this.targetField.getValue());
        }
    }
});

// --- Account page: connection, services, short status of both ---
Ext.define("SYNO.SDS.iCloudSync.AccountTab", {
    extend: "Ext.Panel",

    // Same look as the photo overview: status card, then detail cards
    constructor: function (config) {
        var self = this;
        this.accountData = null;
        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("tab:account"),
            border: false,
            autoScroll: true,
            bodyStyle: "background: #f5f8fb;",
            html: "",
            listeners: { activate: function () { self.refresh(); } }
        }, config);
        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
        SYNO.SDS.iCloudSync._bindActions(this, function (action) {
            if (action === "reauth") SYNO.SDS.iCloudSync.triggerReauth();
            else if (action === "import") self.runImport();
            else if (action === "recheck") self.clearAccount();
            else SYNO.SDS.iCloudSync.toggleService(action);
        });
    },

    loadAccount: function (accountData) {
        this.accountData = accountData;
        if (this.isVisible()) this.refresh();
    },

    _emptyHtml: function () {
        var T = SYNO.SDS.iCloudSync._T;
        return '<div style="text-align: center; padding: 60px 20px 30px; color: #999;">' +
            '<div style="font-size: 48px; margin-bottom: 16px;">☁</div>' +
            '<h2 style="color: #555; margin-bottom: 8px;">' + T("app:title") + '</h2>' +
            '<p>' + T("overview:empty_subtitle") + '</p></div>';
    },

    // No account yet: offer the import, but only if iCloud Photo Sync's
    // data is there — new users never see it
    clearAccount: function () {
        var self = this;
        this.accountData = null;
        if (!this.body) return;
        this.body.update(this._emptyHtml());
        this.appWin.apiRequest("migrate", { action: "check" }, function (success, data) {
            if (!success || !data.available || self.accountData) return;
            self._showImport(data);
        });
    },

    _showImport: function (data) {
        var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode;
        var ids = (data.accounts || []).map(function (a) { return "<b>" + enc(a.apple_id) + "</b>"; }).join(", ");
        var action = data.running
            ? '<div style="color:#b8860b; margin-top: 12px;">' + T("account:import_running") + '</div>' +
              '<div style="margin-top: 12px;"><a href="#" class="ics-ov-action-btn ics-btn-blue ics-btn-disabled">' +
              T("account:btn_import") + '</a> <a href="#" class="ics-ov-action-btn ics-act" data-ics="recheck">' +
              T("account:btn_recheck") + '</a></div>'
            : '<div style="margin-top: 12px;"><a href="#" class="ics-ov-action-btn ics-btn-blue ics-act" data-ics="import">' +
              T("account:btn_import") + '</a></div>';
        this.body.update(this._emptyHtml() +
            '<div style="padding: 0 20px 20px;"><div class="ics-card" style="max-width: 720px; margin: 0 auto;">' +
            '<div class="ics-card-title">' + T("account:import_title") + '</div>' +
            '<div style="font-size: 13px; color: #555; line-height: 1.6;">' + T("account:import_text", [ids]) +
            '<br>' + T("account:import_relogin") + '</div>' + action + '</div></div>');
    },

    runImport: function () {
        var self = this, T = SYNO.SDS.iCloudSync._T;
        this.appWin.apiRequest("migrate", { action: "run" }, function (success, data, errMsg) {
            if (!success) {
                SYNO.SDS.iCloudSync._showMsg(T("overview:status_error"), Ext.util.Format.htmlEncode(errMsg || ""), "error");
                self.clearAccount();
                return;
            }
            SYNO.SDS.iCloudSync._showMsg(T("account:import_title"), T("account:import_done"), "info");
            self.appWin.accountList.refreshAccounts();
            self.appWin.loadStatus();
            // iCloud Photo Sync's folder belonged to its own user: give ours
            // write access too (data-share only covers the default share)
            (data.accounts || []).forEach(function (a) {
                self.appWin.apiRequest("config", { action: "get", account_id: a.id }, function (ok, cfg) {
                    if (ok && cfg && cfg.target_dir) SYNO.SDS.iCloudSync.ensureWritable(self.appWin, cfg.target_dir);
                });
            });
        }, 120000);
    },

    refresh: function () {
        var self = this, a = this.accountData;
        if (!a) {
            this.clearAccount();
            return;
        }
        var photos = null, drive = null, pending = 2;
        var done = function () { if (--pending === 0 && self.accountData === a) self._render(photos, drive); };
        this.appWin.apiRequest("sync", { action: "status", account_id: a.id }, function (ok, d) { if (ok) photos = d; done(); });
        this.appWin.apiRequest("drive", { action: "get", account_id: a.id }, function (ok, d) { if (ok) drive = d; done(); });
    },

    _render: function (photos, drive) {
        var T = SYNO.SDS.iCloudSync._T, enc = Ext.util.Format.htmlEncode, D = SYNO.SDS.iCloudSync.Drive;
        var a = this.accountData, sv = a.services || { photos: true, drive: false };
        var when = SYNO.SDS.iCloudSync.fmtDate;

        var icon, title, sub, btn = "", statusTxt;
        if (a.status === "authenticated") {
            icon = "ics-icon-ok"; title = T("overview:status_signed_in"); sub = T("overview:status_connected");
            statusTxt = '<span class="ics-status-ok">' + T("overview:status_signed_in") + '</span>';
        } else if (a.status === "pending_2fa") {
            icon = "ics-icon-warn"; title = T("overview:status_pending_2fa"); sub = T("overview:status_2fa_pending_msg");
            btn = "ics-btn-blue";
            statusTxt = '<span class="ics-status-warn">' + T("overview:status_wait_2fa") + '</span>';
        } else {
            icon = "ics-icon-err"; title = T("overview:status_reauth_needed"); sub = T("overview:status_session_expired");
            btn = "ics-btn-red";
            statusTxt = '<span class="ics-status-err">' + T("overview:status_reauth_needed") + '</span>';
        }
        // A running sync shows on the account too (states from the status poll)
        var live = (this.appWin.accountList._svc || {})[a.id] || {};
        var syncing = [["photos", T("nav:photos")], ["drive", T("nav:drive")]].filter(function (k) {
            return sv[k[0]] && (live[k[0]] || {}).state === "syncing";
        });
        if (a.status === "authenticated" && syncing.length) {
            icon = "ics-icon-syncing"; title = T("overview:status_syncing");
            sub = syncing.map(function (k) { return k[1]; }).join(" · ");
        }
        var btnHtml = btn ? '<div style="margin-top: 12px;"><a href="#" class="ics-ov-action-btn ' + btn +
            ' ics-act" data-ics="reauth">' + T("overview:btn_reauth") + '</a></div>' : "";

        var photoInfo = "—";
        if (photos) {
            var m = photos.manifest || {};
            photoInfo = T("account:photos_summary", [(m.total_synced || 0).toLocaleString(), D.fmtSize(m.total_size),
                                                      when(photos.finished_at || m.last_sync)]);
        }
        var driveInfo = "—";
        if (drive) {
            var st = drive.stats || {}, p = drive.progress || {};
            driveInfo = !drive.settings.target_dir ? T("drive:status_no_target")
                : T("account:drive_summary", [(st.files || 0).toLocaleString(), D.fmtSize(st.size), when(st.last_run || p.finished_at)]);
        }
        var bar = function (pct) {
            return '<div style="display: flex; align-items: center; gap: 10px;">' +
                '<div style="flex: 0 0 240px; background: #e5e7eb; border-radius: 4px; height: 8px; overflow: hidden;">' +
                '<div style="background: #2a84ff; height: 100%; width: ' + pct + '%; transition: width .3s;"></div></div>' +
                '<span style="color: #888; font-size: 12px;">' + T("overview:status_syncing") + ' · ' + pct + ' %</span></div>';
        };
        var service = function (key, on, label, info) {
            return '<tr><td style="width: 160px;"><span class="ics-act" data-ics="' + key + '" ' +
                'style="display: inline-flex; align-items: center; gap: 10px; cursor: pointer; color: #333;">' +
                '<span class="' + (on ? "syno-ux-checkbox-checked" : "syno-ux-checkbox") + '" style="width:16px;height:16px;"></span>' +
                '<span class="ics-nav-ico ics-nav-ico-' + key + '"></span>' + label + '</span></td>' +
                '<td>' + (!on ? '<span style="color:#999;">' + T("account:service_off") + '</span>'
                    : (live[key] || {}).state === "syncing" ? bar((live[key] || {}).pct || 0) : info) + '</td></tr>';
        };

        this.body.update('<div style="padding: 20px;">' +
            '<div class="ics-card" style="padding: 28px 32px;">' +
            '<div style="display: flex; align-items: center; gap: 20px;">' +
            '<div class="ics-status-icon ' + icon + '"></div>' +
            '<div style="flex: 1;"><div class="ics-status-title">' + title + '</div>' +
            '<div class="ics-status-subtitle">' + sub + '</div>' + btnHtml + '</div>' +
            '</div></div>' +
            '<div class="ics-card"><div class="ics-card-title">' + T("account:services") + '</div>' +
            '<table class="ics-info-table">' +
            service("photos", sv.photos, T("nav:photos"), photoInfo) +
            service("drive", sv.drive, T("nav:drive"), driveInfo) +
            '</table><div style="font-size: 11px; color: #888; margin-top: 10px;">' + T("account:services_help") + '</div></div>' +
            '<div class="ics-card"><div class="ics-card-title">' + T("overview:card_connection_info") + '</div>' +
            '<table class="ics-info-table">' +
            '<tr><td>' + T("overview:label_cloud_type") + '</td><td>' + T("overview:value_apple_icloud") + '</td></tr>' +
            '<tr><td>' + T("overview:label_apple_id") + '</td><td>' + enc(a.apple_id) + '</td></tr>' +
            '<tr><td>' + T("overview:label_status") + '</td><td>' + statusTxt + '</td></tr>' +
            '</table></div></div>');
    }
});

// Switches a service of the account shown on the account page
SYNO.SDS.iCloudSync.toggleService = function (key) {
    var appWin = SYNO.SDS.iCloudSync._activeAppWin;
    var tab = appWin && appWin.detailPanel && appWin.detailPanel.accountTab;
    if (!tab || !tab.accountData) return;
    var a = tab.accountData, sv = a.services || {};
    var params = { action: "set_services", account_id: a.id };
    params[key] = sv[key] ? "0" : "1";
    appWin.apiRequest("account", params, function (success, data) {
        if (!success) return;
        a.services = data.services;
        appWin.accountList.refreshAccounts(a.id);
        // iCloud Drive switched on: prepare its target folder right away
        // (the default home/iCloud/Drive is created and opened to iCloudSync)
        if (key === "drive" && data.services && data.services.drive) {
            appWin.apiRequest("drive", { action: "get", account_id: a.id }, function (ok, d) {
                var target = ok && d && d.settings && d.settings.target_dir;
                if (target) SYNO.SDS.iCloudSync.ensureWritable(appWin, target);
            });
        }
    });
};

Ext.define("SYNO.SDS.iCloudSync.LogViewer", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this;
        var pageSize = 50;

        this.logStore = new Ext.data.JsonStore({
            url: "/webman/3rdparty/iCloudSync/api.cgi",
            baseParams: { method: "log", action: "list", level: "INFO" },
            root: "data",
            totalProperty: "total",
            fields: ["level", "timestamp", "message"],
            autoLoad: false
        });

        this.pagingBar = new SYNO.ux.PagingToolbar({
            store: this.logStore,
            pageSize: pageSize,
            displayInfo: true,
            displayButtons: true,
            displayMsg: SYNO.SDS.iCloudSync._T("log:paging_display"),
            emptyMsg: SYNO.SDS.iCloudSync._T("log:empty_msg")
        });

        this.logGrid = new SYNO.ux.GridPanel({
            store: this.logStore,
            border: false,
            columns: [{
                header: SYNO.SDS.iCloudSync._T("log:col_level"),
                dataIndex: "level",
                width: 80,
                renderer: function (val) {
                    var color = "#333", label = val;
                    if (/error|critical|fatal/i.test(val)) { color = "#c00"; label = SYNO.SDS.iCloudSync._T("log:level_error"); }
                    else if (/warn/i.test(val)) { color = "#b8860b"; label = SYNO.SDS.iCloudSync._T("log:level_warning"); }
                    else if (/info/i.test(val)) { color = "#333"; label = SYNO.SDS.iCloudSync._T("log:level_info"); }
                    else if (/debug/i.test(val)) { color = "#999"; label = SYNO.SDS.iCloudSync._T("log:level_debug"); }
                    return '<span style="color:' + color + ';">' + Ext.util.Format.htmlEncode(label) + '</span>';
                }
            }, {
                header: SYNO.SDS.iCloudSync._T("log:col_timestamp"),
                dataIndex: "timestamp",
                width: 150
            }, {
                header: SYNO.SDS.iCloudSync._T("log:col_message"),
                dataIndex: "message",
                id: "log-message",
                renderer: function (val, meta) {
                    // Tracebacks arrive as one multi-line entry: show the
                    // header and the exception line, full text on hover.
                    var lines = String(val || "").split("\n");
                    if (lines.length === 1) {
                        return Ext.util.Format.htmlEncode(val);
                    }
                    // qtip content is HTML: encode each line, then encode
                    // the result once more for the attribute.
                    var html = [];
                    Ext.each(lines, function (ln) {
                        html.push(Ext.util.Format.htmlEncode(ln).replace(/ /g, "&nbsp;"));
                    });
                    meta.attr = 'ext:qtip="' + Ext.util.Format.htmlEncode(html.join("<br>")) + '"';
                    return Ext.util.Format.htmlEncode(lines[0] + " … " + lines[lines.length - 1].trim());
                }
            }],
            autoExpandColumn: "log-message",
            viewConfig: { forceFit: false, emptyText: SYNO.SDS.iCloudSync._T("log:empty_entries") },
            bbar: this.pagingBar
        });

        this.levelCombo = new SYNO.ux.ComboBox({
            store: new Ext.data.ArrayStore({
                fields: ["val", "label"],
                data: [["ERROR", SYNO.SDS.iCloudSync._T("log:level_error")], ["WARNING", SYNO.SDS.iCloudSync._T("log:level_warning")], ["INFO", SYNO.SDS.iCloudSync._T("log:level_info")], ["DEBUG", SYNO.SDS.iCloudSync._T("log:level_debug")]]
            }),
            displayField: "label",
            valueField: "val",
            mode: "local",
            triggerAction: "all",
            editable: false,
            width: 120,
            value: "INFO",
            listeners: {
                select: function (combo, record) {
                    var lvl = record.get("val");
                    self.appWin.apiRequest("log", {
                        action: "set_level",
                        level: lvl
                    });
                    self.logStore.baseParams.level = lvl;
                    self.logStore.load({ params: { start: 0, limit: pageSize } });
                }
            }
        });

        // Lines of one service only (the backend tells them by module)
        this.areaCombo = new SYNO.ux.ComboBox({
            store: new Ext.data.ArrayStore({
                fields: ["val", "label"],
                data: [["", SYNO.SDS.iCloudSync._T("log:area_all")], ["photos", SYNO.SDS.iCloudSync._T("nav:photos")],
                       ["drive", SYNO.SDS.iCloudSync._T("nav:drive")]]
            }),
            displayField: "label", valueField: "val", mode: "local", triggerAction: "all",
            editable: false, width: 120, value: "",
            listeners: {
                select: function (combo, record) {
                    self.logStore.baseParams.area = record.get("val");
                    self.logStore.load({ params: { start: 0, limit: pageSize } });
                }
            }
        });

        this.retentionCombo = new SYNO.ux.ComboBox({
            store: new Ext.data.ArrayStore({
                fields: ["val", "label"],
                data: [
                    ["7", SYNO.SDS.iCloudSync._T("log:retention_7d")],
                    ["14", SYNO.SDS.iCloudSync._T("log:retention_14d")],
                    ["30", SYNO.SDS.iCloudSync._T("log:retention_30d")],
                    ["90", SYNO.SDS.iCloudSync._T("log:retention_90d")],
                    ["0", SYNO.SDS.iCloudSync._T("log:retention_all")]
                ]
            }),
            displayField: "label",
            valueField: "val",
            mode: "local",
            triggerAction: "all",
            editable: false,
            width: 100,
            value: "7",
            listeners: {
                select: function (combo, record) {
                    var days = record.get("val");
                    self.appWin.apiRequest("log", {
                        action: "set_retention",
                        days: days
                    }, function (success) {
                        if (success) {
                            self.logStore.load({ params: { start: 0, limit: pageSize } });
                        }
                    });
                }
            }
        });

        // Load current log level and retention from server
        (function () {
            self.appWin.apiRequest("log", { action: "get_level" }, function (success, data) {
                if (success && data && data.level) {
                    self.levelCombo.setValue(data.level);
                    self.logStore.baseParams.level = data.level;
                    if (self.logStore.getCount() > 0) {
                        self.logStore.load({ params: { start: 0, limit: pageSize } });
                    }
                }
            });
            self.appWin.apiRequest("log", { action: "get_retention" }, function (success, data) {
                if (success && data && data.retention_days !== undefined) {
                    self.retentionCombo.setValue(String(data.retention_days));
                }
            });
        }).defer(100);

        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("tab:log"),
            layout: "fit",
            border: false,
            items: [this.logGrid],
            tbar: [
                { xtype: "tbspacer", width: 4 },
                new SYNO.ux.Button({
                    text: SYNO.SDS.iCloudSync._T("log:btn_refresh"),
                    handler: function () { self.logStore.reload(); }
                }),
                this.clearBtn = new SYNO.ux.Button({
                    text: SYNO.SDS.iCloudSync._T("log:btn_clear"),
                    handler: function () {
                        self.appWin.getMsgBox().confirmDelete(SYNO.SDS.iCloudSync._T("log:confirm_title"), SYNO.SDS.iCloudSync._T("log:confirm_clear"), function (btn) {
                            if (btn === "yes") {
                                self.appWin.apiRequest("log", { action: "clear" }, function () {
                                    self.logStore.reload();
                                });
                            }
                        });
                    }
                }),
                new SYNO.ux.Button({
                    text: SYNO.SDS.iCloudSync._T("log:btn_export"),
                    tooltip: SYNO.SDS.iCloudSync._T("log:btn_export_tooltip"),
                    handler: function () {
                        // Navigate to the CGI endpoint directly — the browser handles
                        // the Content-Disposition: attachment header and prompts to
                        // save the ZIP without leaving the SPA.
                        var url = SYNO.SDS.iCloudSync.apiUrl("method=log_export");
                        window.location.href = url;
                    }
                }),
                "->",
                { xtype: "label", text: SYNO.SDS.iCloudSync._T("log:label_area"), style: "font-size: 12px; color: #666; margin-right: 6px;" },
                this.areaCombo,
                { xtype: "tbspacer", width: 12 },
                { xtype: "label", text: SYNO.SDS.iCloudSync._T("log:label_retention"), style: "font-size: 12px; color: #666; margin-right: 6px;" },
                this.retentionCombo,
                { xtype: "tbspacer", width: 12 },
                { xtype: "label", text: SYNO.SDS.iCloudSync._T("log:label_level"), style: "font-size: 12px; color: #666; margin-right: 6px;" },
                this.levelCombo,
                { xtype: "tbspacer", width: 4 }
            ]
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);

        this.on("activate", function () {
            if (self.logStore.getCount() === 0) {
                self.logStore.load({ params: { start: 0, limit: pageSize } });
            }
        });
        if (this.appWin && this.appWin.isAdmin !== undefined) this.applyAdmin(this.appWin.isAdmin);
    },

    // Clearing logs, log level and retention apply to the whole package
    applyAdmin: function (admin) {
        [this.clearBtn, this.levelCombo, this.retentionCombo].forEach(function (c) { if (c) c.setDisabled(!admin); });
    }
});

// --- About Tab ---
Ext.define("SYNO.SDS.iCloudSync.AboutTab", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var self = this;

        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("tab:about"),
            autoScroll: true,
            bodyStyle: "background: #f7f8fa;",
            html: '<div style="display:flex;align-items:center;justify-content:center;height:100%;min-height:340px;">' +
                  '<div style="text-align:center;">' +
                  '<img src="/webman/3rdparty/iCloudSync/images/icon_64.png" style="width:64px;height:64px;margin-bottom:16px;" />' +
                  '<div style="font-size:18px;font-weight:700;color:#333;margin-bottom:4px;">iCloud Sync</div>' +
                  '<div class="ics-about-version" style="font-size:13px;color:#888;margin-bottom:8px;"></div>' +
                  '<div class="ics-about-update" style="margin-bottom:24px;"></div>' +
                  '<div style="margin-bottom:24px;"><a href="https://github.com/Euphonique/iCloudSync" target="_blank" ' +
                  'style="color:#057feb;text-decoration:none;font-size:13px;">github.com/Euphonique/iCloudSync</a></div>' +
                  '<div style="font-size:13px;color:#888;">Made with ❤ by Pascal Pagel</div>' +
                  '<div><a href="https://www.pascalpagel.de" target="_blank" ' +
                  'style="color:#057feb;text-decoration:none;font-size:13px;">www.pascalpagel.de</a></div>' +
                  '</div></div>'
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);

        this.on("activate", function () {
            self._loadVersion();
            self._checkUpdate();
        });
    },

    _loadVersion: function () {
        var el = this.body && this.body.dom && this.body.dom.querySelector(".ics-about-version");
        if (!el || el.innerHTML) return;
        Ext.Ajax.request({
            url: "/webman/3rdparty/iCloudSync/api.cgi",
            params: { method: "status", action: "get" },
            success: function (resp) {
                try {
                    var d = Ext.decode(resp.responseText);
                    if (d && d.success && d.data && d.data.version) {
                        el.innerHTML = "v" + Ext.util.Format.htmlEncode(d.data.version);
                    }
                } catch (e) {}
            }
        });
    },

    _checkUpdate: function () {
        var self = this;
        var el = this.body && this.body.dom && this.body.dom.querySelector(".ics-about-update");
        if (!el) return;

        el.innerHTML = '<span style="font-size:12px;color:#999;">' +
            Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("about:checking_update")) + '</span>';

        Ext.Ajax.request({
            url: "/webman/3rdparty/iCloudSync/api.cgi",
            params: { method: "update", action: "check" },
            success: function (resp) {
                try {
                    var d = Ext.decode(resp.responseText);
                    if (d && d.success && d.data) {
                        self._renderUpdateInfo(el, d.data);
                    } else {
                        el.innerHTML = "";
                    }
                } catch (e) {
                    el.innerHTML = "";
                }
            },
            failure: function () {
                el.innerHTML = "";
            }
        });
    },

    _renderUpdateInfo: function (el, data) {
        var self = this;
        if (!data.update_available) {
            el.innerHTML = '<span style="font-size:12px;color:#5cb85c;">✓ ' +
                Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("about:up_to_date")) + '</span>';
            return;
        }

        var version = Ext.util.Format.htmlEncode(data.version);
        var notes = data.notes ? Ext.util.Format.htmlEncode(data.notes).replace(/\n/g, "<br>") : "";

        var html = '<div style="background:#fff3cd;border:1px solid #ffc107;border-radius:6px;padding:12px 16px;margin:8px 0;max-width:360px;text-align:left;">' +
            '<div style="font-size:13px;font-weight:600;color:#856404;margin-bottom:6px;">' +
            Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("about:update_available")) + '</div>' +
            '<div style="font-size:12px;color:#856404;margin-bottom:8px;">v' + version + '</div>';

        if (notes) {
            html += '<details style="margin-bottom:10px;"><summary style="font-size:11px;color:#856404;cursor:pointer;">' +
                Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("about:release_notes")) + '</summary>' +
                '<div style="font-size:11px;color:#666;margin-top:6px;max-height:120px;overflow-y:auto;white-space:pre-wrap;">' +
                notes + '</div></details>';
        }

        if (data.spk_url) {
            html += '<a href="' + Ext.util.Format.htmlEncode(data.spk_url) + '" target="_blank" ' +
                'style="font-size:11px;color:#057feb;text-decoration:none;">' +
                Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("about:btn_download_spk")) + '</a>';
        }

        html += '</div>';
        el.innerHTML = html;
    }
});

// --- Status Bar (South Panel) ---
Ext.define("SYNO.SDS.iCloudSync.StatusBar", {
    extend: "Ext.Panel",

    constructor: function (config) {
        var cfg = Ext.apply({
            region: "south",
            height: 30,
            border: true,
            bodyStyle: "padding: 5px 12px; background: #f5f5f5; font-size: 12px; color: #666;",
            html: SYNO.SDS.iCloudSync._T("status:ready")
        }, config);

        delete cfg.appWin;
        this.appWin = config.appWin;
        this.callParent([cfg]);
    },

    updateStatus: function (data) {
        var text = SYNO.SDS.iCloudSync._T("status:ready");
        if (data.sync_status === "syncing") {
            text = SYNO.SDS.iCloudSync._T("status:syncing");
        } else if (data.sync_status === "idle") {
            text = SYNO.SDS.iCloudSync._T("status:ready_with_accounts", [data.accounts]);
            if (data.next_sync) {
                text += SYNO.SDS.iCloudSync._T("status:next_sync_suffix", [data.next_sync]);
            }
        } else if (data.sync_status === "error") {
            text = SYNO.SDS.iCloudSync._T("status:error");
        }
        this.body.update(text);
    }
});

// --- Account Wizard (Add Account Modal) ---
Ext.define("SYNO.SDS.iCloudSync.AccountWizard", {
    extend: "SYNO.SDS.ModalWindow",

    constructor: function (config) {
        var self = this;
        this.currentStep = "login"; // "login" or "2fa"
        this.pendingAccountId = null;
        this.pendingPhoneId = null;
        this.useSmsVerification = false;

        this.statusField = new Ext.form.DisplayField({
            hideLabel: true,
            value: "",
            style: "color: #c00; font-size: 12px; margin-top: 8px;"
        });

        var heroHtml =
            '<div style="text-align:center;padding:20px 0 8px;">' +
                '<img src="/webman/3rdparty/iCloudSync/images/appleicloud.png" style="width:160px;height:160px;display:inline-block;" />' +
                '<div style="font-size:20px;font-weight:600;color:#222;margin-top:10px;">' +
                    Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("wizard:instruction_login")) +
                '</div>' +
            '</div>';

        this.cancelBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("wizard:btn_cancel"),
            handler: function () { self.close(); }
        });

        this.submitBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("wizard:btn_login"),
            btnStyle: "blue",
            handler: function () { self.onSubmit(); }
        });

        var loginBtnRow = {
            xtype: "container",
            layout: "hbox",
            layoutConfig: { align: "middle" },
            items: [
                this.cancelBtn,
                { xtype: "box", flex: 1 },
                this.submitBtn
            ]
        };

        this.loginPanel = new SYNO.ux.FormPanel({
            border: false,
            bodyStyle: "padding: 0 20px 20px; background:#fff;",
            labelAlign: "top",
            defaults: { anchor: "100%" },
            items: [{
                xtype: "displayfield",
                hideLabel: true,
                value: heroHtml
            }, {
                xtype: "syno_textfield",
                hideLabel: true,
                name: "apple_id",
                allowBlank: false,
                emptyText: SYNO.SDS.iCloudSync._T("wizard:label_apple_id")
            }, {
                xtype: "syno_textfield",
                hideLabel: true,
                name: "password",
                inputType: "password",
                allowBlank: false,
                emptyText: SYNO.SDS.iCloudSync._T("wizard:label_password")
            },
            loginBtnRow,
            this.statusField
            ]
        });

        this.tfaStatusField = new Ext.form.DisplayField({
            hideLabel: true,
            value: "",
            style: "color: #c00; font-size: 12px; margin-top: 8px;"
        });

        var tfaHeroHtml =
            '<div style="text-align:center;padding:20px 0 8px;">' +
                '<img src="/webman/3rdparty/iCloudSync/images/appleicloud.png" style="width:160px;height:160px;display:inline-block;" />' +
                '<div style="font-size:20px;font-weight:600;color:#222;margin-top:10px;">' +
                    Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("wizard:title_2fa")) +
                '</div>' +
                '<div style="font-size:13px;color:#666;margin-top:8px;padding:0 20px;">' +
                    Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("wizard:instruction_2fa_init")) +
                '</div>' +
            '</div>';

        this.tfaInfoField = new Ext.form.DisplayField({
            hideLabel: true,
            value: tfaHeroHtml
        });
        this._tfaHeroHtml = tfaHeroHtml;

        this.smsLinkField = new Ext.form.DisplayField({
            hideLabel: true,
            value: ''
        });

        this.tfaCancelBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("wizard:btn_cancel"),
            handler: function () { self.close(); }
        });

        this.tfaSubmitBtn = new SYNO.ux.Button({
            text: SYNO.SDS.iCloudSync._T("wizard:btn_confirm"),
            btnStyle: "blue",
            handler: function () { self.onSubmit(); }
        });

        var tfaBtnRow = {
            xtype: "container",
            layout: "hbox",
            layoutConfig: { align: "middle" },
            items: [
                this.tfaCancelBtn,
                { xtype: "box", flex: 1 },
                this.tfaSubmitBtn
            ]
        };

        this.tfaPanel = new SYNO.ux.FormPanel({
            border: false,
            bodyStyle: "padding: 0 20px 20px; background:#fff;",
            labelAlign: "top",
            defaults: { anchor: "100%" },
            items: [
            this.tfaInfoField,
            {
                xtype: "syno_textfield",
                hideLabel: true,
                name: "code",
                allowBlank: false,
                maxLength: 6,
                emptyText: SYNO.SDS.iCloudSync._T("wizard:placeholder_2fa_code")
            },
            this.smsLinkField,
            tfaBtnRow,
            this.tfaStatusField
            ]
        });

        var cfg = Ext.apply({
            title: SYNO.SDS.iCloudSync._T("wizard:title_add_account"),
            width: 500,
            height: 520,
            resizable: false,
            layout: "card",
            activeItem: 0,
            items: [this.loginPanel, this.tfaPanel]
        }, config);

        delete cfg.appWin;
        delete cfg.accountList;
        delete cfg.reAuthAccountId;
        delete cfg.reAuthAppleId;
        this.appWin = config.appWin;
        this.accountList = config.accountList;
        this.reAuthAccountId = config.reAuthAccountId || null;
        this.reAuthAppleId = config.reAuthAppleId || null;

        // Re-auth mode: prefill Apple ID and lock the field
        if (this.reAuthAccountId) {
            cfg.title = SYNO.SDS.iCloudSync._T("wizard:title_reauth");
            this.pendingAccountId = this.reAuthAccountId;
        }

        this.callParent([cfg]);

        if (this.reAuthAccountId) {
            this.on("afterlayout", function () {
                var f = self.loginPanel.getForm().findField("apple_id");
                if (f && self.reAuthAppleId) {
                    f.setValue(self.reAuthAppleId);
                    f.setReadOnly(true);
                }
            }, this, { single: true });
        }

        // Always refresh the account list on close, so a cancelled new-account
        // (which is now in pending_2fa state on the server) shows up.
        this.on("close", function () {
            if (self.accountList && self.accountList.refreshAccounts) {
                self.accountList.refreshAccounts();
            }
            if (self.appWin && self.appWin.loadStatus) {
                self.appWin.loadStatus();
            }
        });

        // Bind SMS link click via DOM delegation
        this.on("afterrender", function () {
            var el = self.getEl();
            if (el) {
                el.on("click", function (e) {
                    if (e.getTarget("#ics-send-sms")) {
                        e.preventDefault();
                        self.sendSmsCode();
                    }
                });
            }
        });
    },

    setLoading: function (loading) {
        if (this.currentStep === "login") {
            if (this.submitBtn) this.submitBtn.setDisabled(loading);
        } else {
            if (this.tfaSubmitBtn) this.tfaSubmitBtn.setDisabled(loading);
        }
    },

    onSubmit: function () {
        if (this.currentStep === "login") {
            this.doLogin();
        } else {
            this.doVerify2FA();
        }
    },

    doLogin: function () {
        var self = this;
        var form = this.loginPanel.getForm();
        if (!form.isValid()) return;

        var values = form.getFieldValues();
        this.statusField.setValue('<span style="color: #666;">' + SYNO.SDS.iCloudSync._T("wizard:status_connecting") + '</span>');
        this.setLoading(true);

        var loginParams = {
            action: "login",
            apple_id: values.apple_id,
            password: values.password
        };
        if (self.reAuthAccountId) {
            loginParams.account_id = self.reAuthAccountId;
        }
        this.appWin.apiRequest("auth", loginParams, function (success, data, errMsg) {
            self.setLoading(false);

            if (!success) {
                var msg = errMsg || SYNO.SDS.iCloudSync._T("wizard:error_login_failed");
                // Clean up pyicloud internal error format
                msg = msg.replace(/\(.*PyiCloud.*\)/g, "").replace(/[\(\)']/g, "").trim();
                self.statusField.setValue('<span style="color: #c00;">' + Ext.util.Format.htmlEncode(msg) + '</span>');
                return;
            }

            self.pendingAccountId = data.account_id;
            self.pendingPhoneId = null;
            self.useSmsVerification = false;

            if (data.requires_2fa) {
                // Switch to 2FA panel
                self.currentStep = "2fa";
                self.getLayout().setActiveItem(1);
                self.setTitle(SYNO.SDS.iCloudSync._T("wizard:title_2fa"));

                self.tfaInfoField.setValue(
                    '<div style="text-align:center;padding:20px 0 8px;">' +
                        '<img src="/webman/3rdparty/iCloudSync/images/appleicloud.png" style="width:160px;height:160px;display:inline-block;" />' +
                        '<div style="font-size:20px;font-weight:600;color:#222;margin-top:10px;">' +
                            Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("wizard:title_2fa")) +
                        '</div>' +
                        '<div style="font-size:13px;color:#666;margin-top:8px;padding:0 20px;">' +
                            Ext.util.Format.htmlEncode(SYNO.SDS.iCloudSync._T("wizard:instruction_2fa_confirm")) +
                        '</div>' +
                    '</div>'
                );
                self.smsLinkField.setValue(
                    '<div style="margin-top: 8px; font-size: 12px; color: #666;">' +
                    '<a href="#" id="ics-send-sms" style="color: #0070c9;">' + SYNO.SDS.iCloudSync._T("wizard:link_send_sms") + '</a>' +
                    '</div>'
                );
                Ext.defer(function () {
                    var smsEl = Ext.get("ics-send-sms");
                    if (smsEl) {
                        smsEl.on("click", function (e) {
                            e.preventDefault();
                            self.sendSmsCode();
                        });
                    }
                }, 100);
            } else {
                // Login complete
                self.onAuthComplete();
            }
        });
    },

    sendSmsCode: function () {
        var self = this;
        if (!this.pendingAccountId) return;

        this.tfaStatusField.setValue('<span style="color: #666;">' + SYNO.SDS.iCloudSync._T("wizard:status_sending_sms") + '</span>');

        this.appWin.apiRequest("auth", {
            action: "send_sms",
            account_id: this.pendingAccountId
        }, function (success, data, errMsg) {
            if (success) {
                self.useSmsVerification = true;
                self.pendingPhoneId = data.phone_id || null;
                var msg = data.message || SYNO.SDS.iCloudSync._T("wizard:success_sms_sent");
                self.tfaStatusField.setValue('<span style="color: #080;">' + Ext.util.Format.htmlEncode(msg) + '</span>');
            } else {
                self.tfaStatusField.setValue('<span style="color: #c00;">' + Ext.util.Format.htmlEncode(errMsg || SYNO.SDS.iCloudSync._T("wizard:error_sms_failed")) + '</span>');
            }
        });
    },

    doVerify2FA: function () {
        var self = this;
        var form = this.tfaPanel.getForm();
        if (!form.isValid()) return;

        var values = form.getFieldValues();
        this.tfaStatusField.setValue('<span style="color: #666;">' + SYNO.SDS.iCloudSync._T("wizard:status_verifying") + '</span>');
        this.setLoading(true);

        var verifyParams = {
            action: "verify_2fa",
            account_id: this.pendingAccountId,
            code: values.code
        };
        // Only send phone_id if user explicitly requested SMS
        if (this.useSmsVerification && this.pendingPhoneId) {
            verifyParams.phone_id = this.pendingPhoneId;
        }
        this.appWin.apiRequest("auth", verifyParams, function (success, data, errMsg) {
            self.setLoading(false);

            if (!success) {
                var msg = errMsg || SYNO.SDS.iCloudSync._T("wizard:error_invalid_code");
                self.tfaStatusField.setValue('<span style="color: #c00;">' + Ext.util.Format.htmlEncode(msg) + '</span>');
                return;
            }

            self.onAuthComplete();
        });
    },

    onAuthComplete: function () {
        var accountId = this.pendingAccountId || this.reAuthAccountId, appWin = this.appWin;
        this.accountList.refreshAccounts(accountId);
        appWin.loadStatus();
        // A new account starts in the owner's home folder (home/iCloud/…):
        // make sure the package may write there (admins grant it right away)
        if (this.pendingAccountId && !this.reAuthAccountId) {
            appWin.apiRequest("config", { action: "get", account_id: accountId }, function (ok, cfg) {
                if (ok && cfg && cfg.target_dir) SYNO.SDS.iCloudSync.ensureWritable(appWin, cfg.target_dir);
            });
        }
        this.close();
    }
});
