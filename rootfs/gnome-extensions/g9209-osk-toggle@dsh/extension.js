import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as IBusManager from 'resource:///org/gnome/shell/misc/ibusManager.js';
import * as KeyboardUI from 'resource:///org/gnome/shell/ui/keyboard.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as InputSourceManager from 'resource:///org/gnome/shell/ui/status/keyboard.js';

export default class G9209OskToggleExtension extends Extension {
    enable() {
        this._a11ySettings = new Gio.Settings({
            schema_id: 'org.gnome.desktop.a11y.applications',
        });
        this._lastToggleUs = 0;
        this._lastClosedUs = 0;
        this._wasVisible = false;
        this._origUpdateLevel = null;
        this._origSetupKeyboard = null;
        this._kcProto = null;
        this._origKcCommit = null;
        this._origSetPreedit = null;
        this._preeditText = '';
        this._auxText = '';
        this._pinyinBar = null;
        this._pinyinLabel = null;
        this._auxTextNotifyIds = [];

        // 1. 顶栏一键屏幕键盘开关（任意应用/Electron/X11 点一下立即弹/收，不抢焦点）
        this._button = new PanelMenu.Button(0.0, 'G9209 OSK Toggle', true);
        this._button.can_focus = false;
        this._button.reactive = true;

        const iconBox = new St.BoxLayout({
            style_class: 'panel-status-indicators-box',
            y_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        const icon = new St.Icon({
            icon_name: 'input-keyboard-symbolic',
            style_class: 'system-status-icon',
            y_align: Clutter.ActorAlign.CENTER,
        });
        iconBox.add_child(icon);
        this._button.add_child(iconBox);

        this._button.connect('button-press-event', () => {
            this._toggleKeyboard();
            return Clutter.EVENT_STOP;
        });
        this._button.connect('touch-event', (_actor, event) => {
            if (event.type() === Clutter.EventType.TOUCH_END) {
                this._toggleKeyboard();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });

        Main.panel.addToStatusArea(this.uuid, this._button, 0, 'right');

        // 2. 修复中文 IBus (libpinyin) 遇到 AUTO_CAPITALIZATION 首字母大写导致后续按键无响应，
        //    并在屏幕键盘顶部增加拼音预览条 + 候选词翻页按钮
        this._patchKeyboardPrototypes();
        this._hookPreeditAndAux();

        // 3. 修复 Chromium/Electron Wayland text-input-v3 不重发 enable() 导致 GNOME 48 不自动弹键盘
        if (Main.keyboard) {
            this._wasVisible = !!Main.keyboard.visible;
            this._visChangedId = Main.keyboard.connect('visibility-changed', () => {
                const nowVis = !!Main.keyboard.visible;
                if (this._wasVisible && !nowVis) {
                    this._lastClosedUs = GLib.get_monotonic_time();
                    this._preeditText = '';
                    this._auxText = '';
                    this._refreshPinyinBar();
                } else if (nowVis) {
                    this._attachPinyinBar(Main.keyboard.keyboardActor);
                    this._refreshPinyinBar();
                }
                this._wasVisible = nowVis;
            });
        }

        if (Main.inputMethod) {
            this._cursorLocId = Main.inputMethod.connect('cursor-location-changed', () => {
                this._maybeAutoOpen();
            });
        }

        this._ibusManager = IBusManager.getIBusManager();
        if (this._ibusManager) {
            this._ibusFocusInId = this._ibusManager.connect('focus-in', () => {
                this._maybeAutoOpen();
            });
            this._ibusFocusOutId = this._ibusManager.connect('focus-out', () => {
                this._preeditText = '';
                this._auxText = '';
                this._refreshPinyinBar();
            });
            this._hookAuxLabel();
        }

        this._inputSourceManager = InputSourceManager.getInputSourceManager();
        if (this._inputSourceManager) {
            this._srcChangedId = this._inputSourceManager.connect('current-source-changed', () => {
                this._ensureLowercaseForIbus();
                this._refreshPinyinBar();
            });
        }
    }

    _attachPinyinBar(ka) {
        if (!ka)
            return;
        if (this._pinyinBar && this._pinyinBar.get_parent() === ka)
            return;
        if (this._pinyinBar) {
            this._pinyinBar.destroy();
            this._pinyinBar = null;
            this._pinyinLabel = null;
        }

        const bar = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            x_expand: true,
            style: 'padding: 4px 12px; spacing: 8px; background-color: rgba(255,255,255,0.08); border-bottom: 1px solid rgba(255,255,255,0.12);',
            visible: false,
        });

        const label = new St.Label({
            text: '',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
            style: 'font-size: 15pt; font-weight: 600; color: #ffffff;',
        });
        bar.add_child(label);

        const makePageBtn = (glyph, fn) => {
            const btn = new St.Button({
                label: glyph,
                can_focus: false,
                reactive: true,
                style: 'padding: 2px 12px; font-size: 13pt; border-radius: 6px; background-color: rgba(255,255,255,0.14); color: #ffffff;',
            });
            let lastTap = 0;
            const fire = () => {
                const now = GLib.get_monotonic_time();
                if (now - lastTap < 150000)
                    return;
                lastTap = now;
                fn();
            };
            btn.connect('button-press-event', () => {
                fire();
                return Clutter.EVENT_STOP;
            });
            btn.connect('touch-event', (_a, ev) => {
                if (ev.type() === Clutter.EventType.TOUCH_END) {
                    fire();
                    return Clutter.EVENT_STOP;
                }
                return Clutter.EVENT_PROPAGATE;
            });
            return btn;
        };

        bar.add_child(makePageBtn('◀', () => {
            this._ibusManager?._candidatePopup?._panelService?.page_up();
        }));
        bar.add_child(makePageBtn('▶', () => {
            this._ibusManager?._candidatePopup?._panelService?.page_down();
        }));

        ka.insert_child_at_index(bar, 0);
        this._pinyinBar = bar;
        this._pinyinLabel = label;
    }

    _refreshPinyinBar() {
        if (!this._pinyinBar || !this._pinyinLabel)
            return;
        // 优先显示 auxText（display-style=0/2 时为拼音），否则显示 preeditText（display-style=1 时为拼音）
        const text = (this._auxText || this._preeditText || '').trim();
        if (text.length > 0 && Main.keyboard?.visible) {
            this._pinyinLabel.text = text;
            this._pinyinBar.show();
        } else {
            this._pinyinLabel.text = '';
            this._pinyinBar.hide();
        }
    }

    _hookPreeditAndAux() {
        const im = Main.inputMethod;
        if (im && !this._origSetPreedit && typeof im.set_preedit_text === 'function') {
            this._origSetPreedit = im.set_preedit_text.bind(im);
            const orig = this._origSetPreedit;
            const self = this;
            im.set_preedit_text = function (text, cursor, anchor, mode) {
                self._preeditText = text || '';
                self._refreshPinyinBar();
                return orig(text, cursor, anchor, mode);
            };
        }
    }

    _hookAuxLabel() {
        const aux = this._ibusManager?._candidatePopup?._auxText;
        if (!aux || this._auxTextNotifyIds.length > 0)
            return;
        const sync = () => {
            this._auxText = aux.visible ? (aux.text || '') : '';
            this._refreshPinyinBar();
        };
        this._auxTextNotifyIds.push(aux.connect('notify::text', sync));
        this._auxTextNotifyIds.push(aux.connect('notify::visible', sync));
    }

    _patchKeyboardController(kc) {
        if (!kc || this._origKcCommit)
            return;
        const proto = Object.getPrototypeOf(kc);
        if (!proto || typeof proto.commit !== 'function')
            return;

        this._kcProto = proto;
        this._origKcCommit = proto.commit;
        const origCommit = this._origKcCommit;

        proto.commit = async function (str, modifiers) {
            if (this._currentSource?.type === InputSourceManager.INPUT_SOURCE_TYPE_IBUS &&
                (!modifiers || modifiers.size === 0) &&
                Main.inputMethod.currentFocus &&
                !Main.inputMethod.hasPreedit() &&
                typeof str === 'string' &&
                /^[A-Z]$/.test(str)) {
                Main.inputMethod.commit(str);
                return;
            }
            return origCommit.call(this, str, modifiers);
        };
    }

    _patchKeyboardPrototypes() {
        const kbdProto = KeyboardUI.Keyboard?.prototype;
        if (!kbdProto)
            return;

        if (!this._origUpdateLevel && typeof kbdProto._updateLevelFromHints === 'function') {
            this._origUpdateLevel = kbdProto._updateLevelFromHints;
            const origUpdateLevel = this._origUpdateLevel;

            kbdProto._updateLevelFromHints = function (userInputHappened) {
                const isIbus = this._keyboardController?._currentSource?.type ===
                    InputSourceManager.INPUT_SOURCE_TYPE_IBUS;
                if (isIbus) {
                    this._contentHint &= ~(
                        Clutter.InputContentHintFlags.AUTO_CAPITALIZATION |
                        Clutter.InputContentHintFlags.TITLECASE
                    );
                    if (this._surroundingTextId) {
                        Main.inputMethod.disconnect(this._surroundingTextId);
                        this._surroundingTextId = 0;
                    }
                    if (!this._latched)
                        this._setActiveLevel('default');
                    return;
                }
                return origUpdateLevel.call(this, userInputHappened);
            };
        }

        if (Main.keyboard?.keyboardActor?._keyboardController) {
            this._patchKeyboardController(Main.keyboard.keyboardActor._keyboardController);
            this._attachPinyinBar(Main.keyboard.keyboardActor);
            this._ensureLowercaseForIbus();
        } else if (!this._origSetupKeyboard && typeof kbdProto._setupKeyboard === 'function') {
            this._origSetupKeyboard = kbdProto._setupKeyboard;
            const origSetup = this._origSetupKeyboard;
            const self = this;
            kbdProto._setupKeyboard = function () {
                origSetup.call(this);
                self._patchKeyboardController(this._keyboardController);
                self._attachPinyinBar(this);
            };
        }
    }

    _ensureLowercaseForIbus() {
        const ka = Main.keyboard?.keyboardActor;
        if (!ka)
            return;
        this._patchKeyboardController(ka._keyboardController);
        this._attachPinyinBar(ka);
        const isIbus = ka._keyboardController?._currentSource?.type ===
            InputSourceManager.INPUT_SOURCE_TYPE_IBUS;
        if (isIbus && !ka._latched && typeof ka._setActiveLevel === 'function') {
            if (ka._surroundingTextId) {
                Main.inputMethod.disconnect(ka._surroundingTextId);
                ka._surroundingTextId = 0;
            }
            ka._setActiveLevel('default');
        }
    }

    _maybeAutoOpen() {
        if (!this._a11ySettings?.get_boolean('screen-keyboard-enabled'))
            return;
        if (Main.screenShield?.locked)
            return;

        const km = Main.keyboard;
        if (!km || km.visible)
            return;

        const now = GLib.get_monotonic_time();
        if (now - this._lastClosedUs < 800000)
            return;

        Main.layoutManager.keyboardIndex = Main.layoutManager.bottomIndex;
        if (km.keyboardActor) {
            this._ensureLowercaseForIbus();
            km.keyboardActor.open(true);
        } else {
            km.open(Main.layoutManager.bottomIndex);
        }
    }

    _toggleKeyboard() {
        const now = GLib.get_monotonic_time();
        if (now - this._lastToggleUs < 300000)
            return;
        this._lastToggleUs = now;

        if (!this._a11ySettings.get_boolean('screen-keyboard-enabled'))
            this._a11ySettings.set_boolean('screen-keyboard-enabled', true);

        const km = Main.keyboard;
        if (!km)
            return;

        if (km.visible) {
            this._lastClosedUs = now;
            if (km.keyboardActor)
                km.keyboardActor.close(true);
            else
                km.close();
        } else {
            Main.layoutManager.keyboardIndex = Main.layoutManager.bottomIndex;
            if (km.keyboardActor) {
                this._ensureLowercaseForIbus();
                km.keyboardActor.open(true);
            } else {
                km.open(Main.layoutManager.bottomIndex);
            }
        }
    }

    disable() {
        if (this._origSetPreedit && Main.inputMethod) {
            delete Main.inputMethod.set_preedit_text;
            this._origSetPreedit = null;
        }
        const aux = this._ibusManager?._candidatePopup?._auxText;
        if (aux) {
            for (const id of this._auxTextNotifyIds)
                aux.disconnect(id);
        }
        this._auxTextNotifyIds = [];

        if (this._pinyinBar) {
            this._pinyinBar.destroy();
            this._pinyinBar = null;
            this._pinyinLabel = null;
        }
        if (this._origUpdateLevel && KeyboardUI.Keyboard?.prototype) {
            KeyboardUI.Keyboard.prototype._updateLevelFromHints = this._origUpdateLevel;
            this._origUpdateLevel = null;
        }
        if (this._origSetupKeyboard && KeyboardUI.Keyboard?.prototype) {
            KeyboardUI.Keyboard.prototype._setupKeyboard = this._origSetupKeyboard;
            this._origSetupKeyboard = null;
        }
        if (this._origKcCommit && this._kcProto) {
            this._kcProto.commit = this._origKcCommit;
            this._origKcCommit = null;
            this._kcProto = null;
        }
        if (this._srcChangedId && this._inputSourceManager) {
            this._inputSourceManager.disconnect(this._srcChangedId);
            this._srcChangedId = 0;
        }
        this._inputSourceManager = null;

        if (this._visChangedId && Main.keyboard) {
            Main.keyboard.disconnect(this._visChangedId);
            this._visChangedId = 0;
        }
        if (this._cursorLocId && Main.inputMethod) {
            Main.inputMethod.disconnect(this._cursorLocId);
            this._cursorLocId = 0;
        }
        if (this._ibusFocusInId && this._ibusManager) {
            this._ibusManager.disconnect(this._ibusFocusInId);
            this._ibusFocusInId = 0;
        }
        if (this._ibusFocusOutId && this._ibusManager) {
            this._ibusManager.disconnect(this._ibusFocusOutId);
            this._ibusFocusOutId = 0;
        }
        this._ibusManager = null;

        if (this._button) {
            this._button.destroy();
            this._button = null;
        }
        this._a11ySettings = null;
    }
}
