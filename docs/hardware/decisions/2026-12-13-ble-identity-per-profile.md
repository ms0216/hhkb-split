# 登録先ごとに別の Bluetooth アドレスを持たせる（2026-12-13）

**状態: 最初の版（b7d913a）は実機で起動直後に止まった。直した版は実機未確認。**

## ⚠️ 2026-12-13: 最初の版を焼いたら起動直後に止まった

- 症状: Windows が「USB デバイスが認識されません」。Fn+Ctrl+Esc で XIAO-SENSE が出ない
- 復旧: **底板を開け、XIAO のリセットを 2 回押して**、10/18 の main の版を焼き直した。打てるようになった
- **ログは無い**（左は SWDIO のランドが剥がれていて RTT が使えない。止まったまま USB が上がらないので USB のログも出ない）
- 原因の候補（**推定。測っていない**）: main スレッドのスタックのあふれ。
  ZMK は `main()` → `settings_load()` → ble の commit の中で BLE の起動を終える
  （`zmk/app/src/main.c`）。main のスタックは 1024（ビルドの記録の `.config`）。
  そこで識別子の作成と、**普通の広告より深い拡張広告の開始**が走っていた。
  スタックの守り（`CONFIG_HW_STACK_PROTECTION=y`）で例外になり、Zephyr の既定の
  処理が止まったままにした（`kernel/fatal.c` の `arch_system_halt`）—— 症状と合う
- 直したこと:
  1. 識別子の作成と最初の広告を system workqueue（2048）へ移した（差分）
  2. `CONFIG_MAIN_STACK_SIZE=2048`（左の conf）
  3. **安全網**（`firmware/src/boot_guard.c`）: 落ちたら止まらず再起動し、
     続けて 2 回落ちたら 3 回目の起動で書き込みモードに入る。次からは分解せずに戻れる
- **焼く順番**: まず安全網の試験版（`hhkb_split_left-guard-selftest`。わざと落ちる）で、
  XIAO-SENSE が勝手に出ることを確かめる → それから本命の版
- 教訓: **起動で止まると戻せない作りのまま、実機で確かめていない変更を焼かせた。**
  戻し方を先に用意してから焼かせる

## ⚠️ 2026-12-13（2 回目）: workqueue へ移した版も起動のたびに落ちた → デッドロック

- 症状: USB の抜き差し音が 2〜3 回 → XIAO-SENSE。**安全網は効いた**（分解せずに戻れた）
- ログ（`hhkb_split_left-podR-encB-log`。落ちても 60 秒ログを流してから再起動する版）:
  `Created identity 1..4` → `Profile 2 was bonded under the shared identity` で**止まった**。
  次に出るはずの `set_profile_address` の `Setting profile addr …` が出ていない
  → **`bt_unpair()` の中で止まった**（**実測**）
- 原因（Zephyr v4.1.0+zmk-fixes のソースで確かめた）:
  - `settings_load()` は**すべての commit のあいだ `settings_lock` を握る**
    （`subsys/settings/src/settings_store.c` の `settings_load_subtree`）
  - **HCI 命令は system workqueue が送る**（`hci_core.c` の `bt_tx_irq_raise` → `k_work_submit(&tx_work)`）
  - `bt_unpair()` は鍵の消去で設定を書く → **workqueue の上で `settings_lock` を待つ**
  - 鍵を握った main が後ろの commit で HCI 命令を出す（例: 右手を探す走査の開始）と、
    送るはずの workqueue が鍵待ちで動かない → 互いに待つ
  - 最初の版（1 回目）も同じかもしれない（main の上で同じ処理をしていた）。**確かめていない**
- 直したこと: 起動処理の頭で `settings_lock` を**待たずに覗き**（`K_NO_WAIT`）、
  握られていれば 10ms 後にやり直す。`settings_load()` が返ってから識別子を作る（差分）
- 教訓: **workqueue の上で鍵を待たない。**Bluetooth の命令もそこを通る

## 何が起きていたか

利用者の報告（2026-12-13）:「切り替えると PC に表示される ID も変わる。
複数台がうまくいかない」。

ZMK は **全部の登録先で 1 つのアドレス（`BT_ID_DEFAULT`）** を使う
（`zmk/app/src/ble.c`。2026-12-13 の main で `BT_ID_DEFAULT` を 9 か所
固定で使っていた）。ホストから見ると、どの番号に登録しても同じ 1 台である。

そこに `firmware/src/profile_name.c` が、切り替えのたびに広告名を
`SSKB_1`→`SSKB_2` と書き換えていた。**1 台の名前を変えているので、
全部のホストで名前が変わる。**「実機の `HHKB-Hybrid_n` と同じ作り」と
書いて入れたが、名前だけ真似てもアドレスが 1 つでは同じにならない。

## 決めたこと

登録先 i を Bluetooth の識別子 i で広告・接続・結合する。各ホストには
別のキーボード（`SSKB_1`…）として登録され、名前も変わらない。
**名前を `SSKB` に固定する案は、利用者が退けた**（HHKB と同じ使い勝手にしたい）。

ZMK に識別子を分ける設定は無いので、**ZMK 本体の `ble.c` に差分を当てる**:

| 物 | 場所 |
|---|---|
| 差分 | `patches/zmk/0001-ble-one-identity-per-profile.patch`（`CONFIG_HHKB_BLE_PROFILE_IDENTITY` が無ければ何も変えない） |
| 当てる所 | `.github/workflows/build.yml` の「Apply ZMK patches」。公式の再利用ワークフローには段を差し込めないので、**中身を写した** |
| 当たっていないビルドを落とす | `firmware/src/profile_identity.c`（差分が定義する記号を参照する。無ければリンクで落ちる） |
| 設定 | `hhkb_split_left.conf` の `CONFIG_HHKB_BLE_PROFILE_IDENTITY=y`・`CONFIG_BT_ID_MAX=5`・`CONFIG_BT_EXT_ADV=y` |
| 検査 | `tools/test_firmware.py::test_each_profile_has_its_own_bluetooth_identity`（3 通り壊して、3 通りとも落ちることを確かめた） |

差分がしていること:

1. 起動時、足りない識別子を `bt_id_create` で作る（ホストが `bt/id` に保存するので、作るのは最初の 1 回だけ）
2. 広告を今の登録先の識別子で出す。切り替えたら広告を止めて張り直す（元の ZMK は「広告中 → 広告中」を何もしない）
3. 接続の検索・結合の削除・「今の登録先の接続か」の判定を、その登録先の識別子で行う
4. 今の登録先の識別子以外に来た接続には、登録させない
5. **古いファームで 2〜5 番に登録したホストの結合を消し、その番号を空ける**（識別子 0 番に結合していて、新しいアドレスでは繋がらないため）。1 番は識別子 0 番のままなので、そのまま使える

## 効く条件と、何で確かめたか

| 条件 | 確かめたもの | 外の事実か |
|---|---|---|
| ZMK は全登録先で 1 つのアドレス | ZMK main（603bc3c）の `ble.c` を読んだ | ✅ ソース |
| 識別子の数 ≥ 登録先の数（5） | `ble.h`: `ZMK_BLE_PROFILE_COUNT = BT_MAX_PAIRED − 周辺の数`、分割の左は `BT_MAX_PAIRED` 既定 6（`split/bluetooth/Kconfig.defaults`）。差分の `BUILD_ASSERT` でも落とす | ✅ ソース |
| **右手を探す走査中に、0 番以外のアドレスで広告できるか** | Zephyr（zmk 版 v4.1.0+zmk-fixes）`host/id.c`: 普通の広告は 1 つしかない乱数アドレスを書き換える（`set_random_address`）。走査中の書き換えは仕様で禁止（Core Spec Vol 4 Part E 7.8.4）。拡張広告なら広告ごとのアドレスになる（`bt_id_set_adv_random_addr`）→ **`BT_EXT_ADV` を入れた** | ✅ ソース。**実機は未確認** |
| 作った識別子が起動の順で作れるか | Zephyr `settings.c`: 静的ハンドラ（bt）の commit が動的ハンドラ（ZMK の ble）より先。bt の commit で識別子 0 番が用意されてから、ZMK の commit で 1 番以降を作る | ✅ ソース |
| 差分が ZMK の今の main に当たるか | `git apply --check` で確認（603bc3c）。**main が `ble.c` を変えたら CI の段で赤になる** | ✅ |
| コンパイルが通るか | **CI のビルドで確かめる**（手元に Zephyr SDK が無い） | — |

## 影響（信号の流れの端まで）

- **右手との結合**: 識別子 0 番のまま。変えていない
- **HID の送り先**: `hog.c` は `zmk_ble_active_profile_conn()` を使う → 差分で今の登録先の識別子から探すようになった
- **LED の状態表示（`status_led.c`）**: ZMK の公開 API（`zmk_ble_active_profile_is_connected` など）しか見ていない → その中身が識別子つきになったので、そのまま正しい
- **キーボード LED 報告（Caps など）**: `hog.c` が相手のアドレスだけで登録先を探す。**同じ PC を 2 つの番号に登録すると、最初の番号として扱われる**（実用上は起きにくいので残した）
- **電池・メモリ**: 拡張広告の分だけ RAM が増える。**量は CI のビルドの記録で見る**
- **全部の左手の版**（`-log`・`-rtt` など）に入る（左の conf に書いたため）

## 利用者がすること（焼いたあと）

1. 1 番の PC はそのまま使える
2. 2〜4 番に登録していた PC では、古い `SSKB_n` を**PC 側で削除**し、`Fn+Q` → `Fn+Ctrl+n` で登録し直す
   （キーボード側の古い結合は、差分が起動時に消す）

## まだ確かめていないこと（実機でしか分からない）

- [ ] 1〜4 番がそれぞれ別の機器としてホストに並ぶか（アドレスが違うか）
- [ ] 切り替えても、ほかのホストの表示名が変わらないか
- [ ] 右手を外した状態（走査中）で 2 番以降の広告が出るか、右手が繋がり直せるか（拡張広告の前提）
- [ ] 古いファームから焼き直したとき、1 番が繋がったままで、2〜4 番が登録し直せるか
- [ ] 実機の HHKB が本当に番号ごとに別アドレスか（取説の「HHKB-Hybrid_n」からの推定）
