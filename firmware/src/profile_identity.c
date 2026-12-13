/*
 * 登録先ごとに別の Bluetooth アドレスを持たせる（実機の使い勝手）。
 *
 * 本体は ZMK の app/src/ble.c に当てる差分
 * （patches/zmk/0001-ble-one-identity-per-profile.patch）。このファイルは
 * 「その差分が本当に当たっているか」と「前提の設定が入っているか」を
 * **ビルドで落とす**ためだけにある。Kconfig を y にしただけで差分が
 * 当たっていないと、何も変わらないまま緑のビルドが出てしまう。
 *
 * なぜ拡張広告（BT_EXT_ADV）が要るか:
 *   左手（セントラル）は、右手を探す間ずっと走査している。走査は
 *   0 番の識別子の乱数静的アドレスを使う。普通の広告で 1〜4 番の
 *   アドレスを出すには、コントローラに 1 つしかない「乱数アドレス」を
 *   書き換える必要があり、**走査中の書き換えは仕様で禁止**
 *   （Core Spec Vol 4 Part E 7.8.4。Zephyr host/id.c の set_random_address が
 *   -EACCES を返す）。逆に 1〜4 番の広告中は走査が 0 番のアドレスに戻せない。
 *   拡張広告なら広告ごとに自分のアドレスを持てる
 *   （HCI LE Set Advertising Set Random Address。host/id.c の
 *   bt_id_set_adv_random_addr）。
 *
 * SPDX-License-Identifier: MIT
 */

#include <errno.h>

#include <zephyr/init.h>
#include <zephyr/kernel.h>

BUILD_ASSERT(IS_ENABLED(CONFIG_BT_EXT_ADV),
             "登録先ごとのアドレスには CONFIG_BT_EXT_ADV=y が要る（理由は冒頭）");
BUILD_ASSERT(IS_ENABLED(CONFIG_BT_CTLR_ADV_EXT),
             "コントローラ側の拡張広告（BT_CTLR_ADV_EXT）が無いと、ホストは普通の広告に戻る");

/* 差分が定義する。当たっていなければここでリンクが落ちる。 */
extern const int zmk_ble_hhkb_profile_identity_patched;

static int profile_identity_check(void) {
    return zmk_ble_hhkb_profile_identity_patched == 1 ? 0 : -ENOTSUP;
}

SYS_INIT(profile_identity_check, APPLICATION, CONFIG_APPLICATION_INIT_PRIORITY);
