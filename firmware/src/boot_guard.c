/*
 * 起動のたびに落ちるファームから、分解せずに戻るための安全網。
 *
 * 2026-12-13、登録先ごとのアドレスを入れた左手のファームが起動直後に
 * 止まった。キー（Fn+Ctrl+Esc）で書き込みモードに入れず、**底板を開けて
 * XIAO のリセットを 2 回押すしかなかった**（組み上げると押せない）。
 *
 * 仕組み:
 *   1. 致命的なエラー（スタックあふれ・k_panic など）で止まる代わりに、
 *      「落ちた回数」を数えて再起動する（k_sys_fatal_error_handler を差し替える。
 *      Zephyr の既定は止まったままになる: kernel/fatal.c の arch_system_halt）
 *   2. 起動の早い段階でその回数を見て、HHKB_BOOT_GUARD_CRASHES 回続いていたら
 *      書き込みモード（XIAO-SENSE）で再起動する。&bootloader と同じ手順
 *      （zmk/app/src/behaviors/behavior_reset.c: bootmode_set → SYS_REBOOT_WARM）
 *   3. 起動から HHKB_BOOT_GUARD_HEALTHY_S 秒もったら、回数を 0 に戻す
 *
 * 回数の置き場は GPREGRET2:
 *   - 再起動をまたいで残り、電源を入れ直すと 0 に戻る（nRF52840 の保持レジスタ）
 *   - **Adafruit のブートローダーは GPREGRET しか触らない**（GPREGRET2 は使わない。
 *     Adafruit_nRF52_Bootloader の src/main.c を 2026-12-13 に確認）
 *   - ZMK の書き込みモードの印は GPREGRET（gpregret1）。重ならない
 *     （zmk/app/dts/common/nordic/nrf52840_uf2_boot_mode.dtsi）
 *   RAM の noinit は使わない。リセットのたびにブートローダーが先に走り、
 *   RAM を上書きしうるため。
 *
 * SPDX-License-Identifier: MIT
 */

#include <zephyr/fatal.h>
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/logging/log_ctrl.h>
#include <zephyr/retention/bootmode.h>
#include <zephyr/sys/reboot.h>

#include <nrfx.h>

LOG_MODULE_REGISTER(hhkb_boot_guard, CONFIG_LOG_DEFAULT_LEVEL);

#define GUARD_MAGIC 0xA0
#define GUARD_MAGIC_MASK 0xF0
#define GUARD_COUNT_MASK 0x0F

BUILD_ASSERT(CONFIG_HHKB_BOOT_GUARD_CRASHES <= GUARD_COUNT_MASK);

static uint8_t crashes_so_far(void) {
    uint8_t v = (uint8_t)NRF_POWER->GPREGRET2;
    return (v & GUARD_MAGIC_MASK) == GUARD_MAGIC ? (v & GUARD_COUNT_MASK) : 0;
}

static void set_crashes(uint8_t n) {
    NRF_POWER->GPREGRET2 = n == 0 ? 0 : (GUARD_MAGIC | (n & GUARD_COUNT_MASK));
}

#if CONFIG_HHKB_BOOT_GUARD_REBOOT_DELAY_S > 0
/*
 * ログを読むための版だけ。すぐ再起動すると、落ちたときのログ（Zephyr の
 * 障害ダンプ・BT_ASSERT の行）が USB へ流れる前に消える。
 * スレッドの中で落ちたなら、そのスレッドだけ止めて（ハンドラから戻ると
 * kernel/fatal.c が k_thread_abort する）しばらく生かし、ログを流してから再起動する。
 * 割り込みの中・k_panic は戻れないので、すぐ再起動する。
 */
static atomic_t crashed;

static void delayed_reboot(struct k_timer *timer) {
    ARG_UNUSED(timer);
    sys_reboot(SYS_REBOOT_COLD);
}

static K_TIMER_DEFINE(delayed_reboot_timer, delayed_reboot, NULL);
#endif

void k_sys_fatal_error_handler(unsigned int reason, const struct arch_esf *esf) {
    uint8_t n = crashes_so_far();
    if (n < GUARD_COUNT_MASK) {
        n++;
    }
    set_crashes(n);

#if CONFIG_HHKB_BOOT_GUARD_REBOOT_DELAY_S > 0
    /*
     * スレッドで落ちたか: 積まれた xPSR の IPSR（下位 9 ビット）が 0。
     * k_is_in_isr() は使えない（ここは障害の例外の中なので常に真）
     */
    bool in_thread = esf != NULL && (esf->basic.xpsr & 0x1FF) == 0;
    if (in_thread && reason != K_ERR_KERNEL_PANIC) {
        atomic_set(&crashed, 1);
        /* LOG_PANIC は呼ばない。呼ぶと後回しのログ処理が止まり、USB へ流れなくなる */
        LOG_ERR("致命的なエラー %u（%u 回目）。スレッド %p を止め、%d 秒後に再起動する", reason, n,
                (void *)k_current_get(), CONFIG_HHKB_BOOT_GUARD_REBOOT_DELAY_S);
        k_timer_start(&delayed_reboot_timer, K_SECONDS(CONFIG_HHKB_BOOT_GUARD_REBOOT_DELAY_S),
                      K_NO_WAIT);
        return;
    }
#endif

    LOG_PANIC();
    LOG_ERR("致命的なエラー %u（%u 回目）。再起動する", reason, n);
    sys_reboot(SYS_REBOOT_COLD);
    CODE_UNREACHABLE;
}

static void healthy_work_cb(struct k_work *work) {
    ARG_UNUSED(work);
#if CONFIG_HHKB_BOOT_GUARD_REBOOT_DELAY_S > 0
    if (atomic_get(&crashed)) {
        return; /* 落ちたあと再起動を待っている。数を戻すと書き込みモードに辿り着かない */
    }
#endif
    if (crashes_so_far() != 0) {
        LOG_INF("起動から %d 秒もった。落ちた回数を 0 に戻す", CONFIG_HHKB_BOOT_GUARD_HEALTHY_S);
    }
    set_crashes(0);
}

static K_WORK_DELAYABLE_DEFINE(healthy_work, healthy_work_cb);

#if IS_ENABLED(CONFIG_HHKB_BOOT_GUARD_SELFTEST)
/* 安全網そのものを確かめる版。起動のたびに落ちる。焼いて XIAO-SENSE が勝手に出れば合格。 */
static int boot_guard_selftest(void) {
    LOG_ERR("安全網の試験版: わざと落ちる");
    k_panic();
    return 0;
}
SYS_INIT(boot_guard_selftest, APPLICATION, 99);
#endif

static int boot_guard_init(void) {
    uint8_t n = crashes_so_far();

    if (n >= CONFIG_HHKB_BOOT_GUARD_CRASHES) {
        set_crashes(0);
        int err = bootmode_set(BOOT_MODE_TYPE_BOOTLOADER);
        if (err == 0) {
            sys_reboot(SYS_REBOOT_WARM);
        }
        /* 書き込みモードに入れなければ、普通に起動を続ける（数え直し） */
    }

    k_work_schedule(&healthy_work, K_SECONDS(CONFIG_HHKB_BOOT_GUARD_HEALTHY_S));
    return 0;
}

/* retention（POST_KERNEL 86）と system workqueue の後、ZMK の初期化（APPLICATION）の前 */
BUILD_ASSERT(CONFIG_RETENTION_INIT_PRIORITY < 99);
SYS_INIT(boot_guard_init, POST_KERNEL, 99);
