"""ファームに書いた数字が、回路の設計値とずれていないことを守る。

**ファームは手元でビルドできない**（Zephyr SDK が要る。CI の ZMK ビルドが
唯一のコンパイル確認）。だから「コードとして正しいか」はここでは見られない。

見られるのは**数字の出所が 1 つであること**で、それがこの案件で
繰り返し落とし穴になってきた形（同じ数字を 2 か所に書き、片方だけ動く）。
ゴム足の厚み・bands.py と同じ轍を、ファーム側でも踏まないようにする。
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
SHIELD = ROOT / "config/boards/shields/hhkb_split"
DTSI = SHIELD / "hhkb_split.dtsi"


def _strip_c_comments(text):
    """C のコメントを消す。**注釈の中の語に検査が当たらないようにする。**

    「なぜ直したか」を本文に書くと、その説明文が grep に引っかかる。
    見たいのは実際のコード。
    """
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", " ", text)


def _dt_prop(name):
    m = re.search(rf"^\s*{re.escape(name)}\s*=\s*<(\d+)>", DTSI.read_text(), re.M)
    assert m, f"{DTSI.name} に {name} が無い"
    return int(m.group(1))


def test_the_empty_voltage_comes_from_the_circuit():
    """残量 0% ＝ **この回路が動かなくなる電圧**であること。

    「電池が空になる電圧」ではない。マイコン・74LVC595・マトリクス・
    ホットスワップソケットの下限のうち最も厳しいもの ＋ ショットキーの Vf で
    決まり、tools/circuit.py の BATT_V_MIN が唯一の出所。

    **ここがずれると、まだ動くのに 0% と出る（または 0% にならないまま
    ブラウンアウトする）。**後者は #25b の停止が効かないということ。
    """
    from circuit import BATT_V_MIN

    assert _dt_prop("empty-millivolts") == round(BATT_V_MIN * 1000), (
        f"dtsi の empty-millivolts {_dt_prop('empty-millivolts')} と "
        f"circuit.BATT_V_MIN {BATT_V_MIN}V が食い違っている")


def test_the_full_voltage_comes_from_the_circuit():
    """残量 100% ＝ 新品のアルカリの開路電圧（1.65V × 2 本）。"""
    from circuit import BATT_V_MAX

    assert _dt_prop("full-millivolts") == round(BATT_V_MAX * 1000), (
        f"dtsi の full-millivolts {_dt_prop('full-millivolts')} と "
        f"circuit.BATT_V_MAX {BATT_V_MAX}V が食い違っている")


def test_the_battery_gauge_is_actually_the_alkaline_one():
    """**乾電池用の残量計が実際に選ばれていること。**

    compatible を ZMK 標準へ戻すと、firmware/drivers/battery_alkaline.c は
    どこからも実体化されず、**ビルドは通るのに % はリチウムイオンの曲線に
    戻る**（＝設定しただけで効いていない、そのもの）。
    """
    text = DTSI.read_text()
    assert 'compatible = "hhkb,battery-alkaline"' in text, \
        "vbatt の compatible が hhkb,battery-alkaline でない"
    assert "zmk,battery = &vbatt" in text, "chosen zmk,battery が vbatt を指していない"


def test_both_halves_use_the_state_of_charge_fetch_mode():
    """**driver が出した % を使うモードであること。**

    LITHIUM_VOLTAGE モードだと ZMK 側が自前のリチウム曲線で計算し直すので、
    driver を差し替えた意味が消える。左右とも同じでないと、
    左右で違う % が出る。
    """
    for name in ("hhkb_split_left.conf", "hhkb_split_right.conf"):
        text = (SHIELD / name).read_text()
        assert "CONFIG_ZMK_BATTERY_REPORTING_FETCH_MODE_STATE_OF_CHARGE=y" in text, \
            f"{name} に STATE_OF_CHARGE モードの指定が無い"
        assert "CONFIG_ZMK_BATTERY_REPORTING_FETCH_MODE_LITHIUM_VOLTAGE=y" not in text, \
            f"{name} がリチウムのモードを選んでいる"


def test_the_soft_off_is_enabled_on_both_halves():
    """打ち止めで止まる仕組みが、左右とも積まれていること（#25b）。

    `HHKB_LOW_BATTERY_SOFT_OFF` は `ZMK_PM_SOFT_OFF` に依存しているので、
    それが無いと**黙って機能ごと消える**。
    """
    for name in ("hhkb_split_left.conf", "hhkb_split_right.conf"):
        text = (SHIELD / name).read_text()
        assert "CONFIG_ZMK_PM_SOFT_OFF=y" in text, \
            f"{name} に CONFIG_ZMK_PM_SOFT_OFF=y が無い（#25b が消える）"


def test_the_led_goes_out_before_soft_off():
    """**soft off で LED を消す。**点いたまま寝ると空の電池を舐め続ける。

    2026-10-15 の監査で見つかった実害:
    消灯は `status_led_listener` の `ZMK_ACTIVITY_SLEEP` 分岐にしか無かった。
    だが `zmk_pm_soft_off()` は**その事象を上げない**（ZMK 本体の
    app/src/pm.c。SLEEP を raise するのは app/src/activity.c の 1 箇所だけ）。

    nRF52840 の GPIO は System OFF を越えて状態を保持するので、点灯中に
    soft off が走ると **LED が点いたまま固定される。**
    LED 点灯 1〜2mA に対し待機は 20µA——**50〜100 倍**を、既に空の電池から
    舐め続ける。**soft off を呼ぶのは打ち止め機能（low_battery_off.c）**
    なので、「電池が尽きたので消費を止める」機能そのものが台無しになる。

    ⚠️ **PM デバイス化（DEVICE_DEFINE + PM_DEVICE_DEFINE）は見送った。**
    そちらなら soft off の SUSPEND で自動的に消えるが、**ポッド無しの版
    （`PM_DEVICE=n`）でマクロ展開が壊れてビルドが落ちた**（CI で確認）。
    `PM_DEVICE` を select しているのは `HHKB_STICK_POD` だけ。
    → **直接呼び出しで確実にする。**この検査が「soft off の前に消す」を守る。
    """
    led = _strip_c_comments((ROOT / "firmware/src/status_led.c").read_text())
    assert "hhkb_status_led_off" in led, (
        "消灯を外から呼ぶ口が無い。soft off の前に消せない")

    off = _strip_c_comments((ROOT / "firmware/src/low_battery_off.c").read_text())
    i_off = off.find("hhkb_status_led_off")
    i_soft = off.find("zmk_pm_soft_off()")
    assert i_off != -1, "low_battery_off.c が LED を消していない"
    assert i_soft != -1, "zmk_pm_soft_off() の呼び出しが見つからない"
    assert i_off < i_soft, (
        "LED を消すのが soft off より後ろにある。**消す前に寝てしまう**")


def test_the_cutoff_timer_follows_zmk_sampling():
    """**ZMK が電池を測るのをやめたら、打ち止めの判定もやめる**（案 A）。

    2026-10-15 の監査で見つかった。ZMK の app/src/battery.c は
    `ZMK_ACTIVITY_IDLE`（既定 30 秒の無操作）で
    `k_timer_stop(&battery_timer)` を呼び、**測定を止める**
    （ZMK のソースで確認）。

    こちらのタイマーだけ回し続けると、**止まったあとの古いキャッシュを
    読んで数え続ける**。`alk_channel_get` は保持している値をそのまま返す
    だけで測り直さないので、**古い値で電源を落とすか決める**ことになる。

    → activity を購読して、ACTIVE で動かし IDLE/SLEEP で止める。

    ⚠️ **案 B（自分で sensor_sample_fetch を呼ぶ）に変えるなら、
    この検査も一緒に変えること。**消費は +0.002µA 程度（分圧 1.5µA の 0.13%）
    と見積もったので、見逃しが問題になれば乗り換えてよい。
    """
    src = _strip_c_comments((ROOT / "firmware/src/low_battery_off.c").read_text())

    # ⚠️ **購読の行を名指しで見る。**文字列 "zmk_activity_state_changed" は
    # include の行にも出るので、それだけ数えると ZMK_SUBSCRIPTION を
    # 消しても通ってしまった（変異検査で実際に生き残った）。
    assert re.search(r"ZMK_SUBSCRIPTION\s*\(\s*\w+\s*,\s*zmk_activity_state_changed\s*\)", src), (
        "activity の事象を購読していない。**ZMK が測定を止めても数え続ける**")
    assert re.search(r"ZMK_LISTENER\s*\(", src), "リスナが登録されていない"
    assert "k_timer_stop" in src, (
        "タイマーを止めていない。idle で古いキャッシュを読み続ける")
    assert "ZMK_ACTIVITY_IDLE" in src and "ZMK_ACTIVITY_SLEEP" in src, (
        "IDLE と SLEEP の両方で止めること（ZMK はどちらでも測定を止める）")
    assert "ZMK_ACTIVITY_ACTIVE" in src, (
        "ACTIVE で動かし直していない。**一度止まると二度と判定しない**")


def test_no_usable_transport_counts_as_disconnected():
    """**判定材料が 1 つも無いとき、「繋がっている」に倒さない。**

    2026-10-15 の監査で見つかった。`available` / `enabled` については
    2026-08-16 に潰してあり、コメントもそう書いてあるが、
    **`api == NULL || get_status == NULL` の分岐だけ `continue` のままだった。**

    get_status を持つ transport が 0 個だと、ループ本体が一度も回らず
    最後の `return LINK_CONNECTED`（右は `connected = true`）に素通りする。
    **右の電源を切っても左の緑が出ない**——2026-08-16 に一度潰したのと
    同じ状態に戻る。ビルドも DRC も CI も緑なので誰も気づけない。

    いま上流（ZMK）はどちらの transport も get_status を実装しているので
    顕在化しないが、**「安全側＝未接続に倒す」という方針が片方の分岐にしか
    適用されていない**のは直し残し。
    """
    src = _strip_c_comments((ROOT / "firmware/src/status_led.c").read_text())

    # get_status が無いときに continue していないこと
    assert not re.search(
        r"get_status\s*==\s*NULL\s*\)\s*\{\s*continue\s*;", src), (
        "get_status が無いときに continue している。**1 つも無ければ"
        "『繋がっている』に倒れる**（2026-08-16 と同じ落ち方）")

    # ⚠️ **使われ方まで見る。**個数を数えるだけでは、判定から外しても通った
    # （変異検査で 2 つ生き残った）。
    assert re.search(r"return\s+saw_any\s*\?\s*LINK_CONNECTED\s*:", src), (
        "左: transport を 1 つも見なかったときに LINK_CONNECTED を返している")
    assert re.search(r"if\s*\(\s*connected\s*&&\s*saw_any\s*\)", src), (
        "右: transport を 1 つも見なかったときに LINK_CONNECTED を返している")


def test_the_boot_layer_number_matches_the_keymap():
    """**起動レイヤーの番号が、keymap の定義と一致していること。**

    2026-10-15 の監査で見つかった（`boot_layer` は tools/ にも .github/ にも
    一度も登場せず、**`-win` の版が本当に Windows 面で起動するかを
    誰も見ていなかった**）。

    `firmware/Kconfig` は「1 = BASE_WIN」と主張している。だが番号は
    keymap の `#define` 側にあるので、**レイヤーを並べ替えると黙ってずれる。**
    ずれても ZMK はその番号のレイヤーへ行くだけなので、ビルドも CI も緑のまま
    「Windows 面で起動するはずが別の面だった」になる。
    """
    kc = (ROOT / "firmware/Kconfig").read_text()
    m = re.search(r"config HHKB_BOOT_LAYER_ID.*?default\s+(\d+)", kc, re.S)
    assert m, "HHKB_BOOT_LAYER_ID の既定値が読めない"
    default_id = int(m.group(1))

    km = (ROOT / "config/boards/shields/hhkb_split/hhkb_split.keymap").read_text()
    m2 = re.search(r"#define\s+BASE_WIN\s+(\d+)", km)
    assert m2, "keymap に BASE_WIN の定義が無い"
    base_win = int(m2.group(1))

    assert default_id == base_win, (
        f"Kconfig の既定 {default_id} と keymap の BASE_WIN {base_win} がずれている。"
        "**-win の版が別のレイヤーで起動する**")

    # Kconfig の help が主張している中身も、実際と合っていること
    assert re.search(rf"{base_win}\s*=\s*BASE_WIN", kc), (
        "Kconfig の help が「N = BASE_WIN」と書いている番号が実際と違う")


def test_split_behavior_node_names_fit_the_wire_format():
    """**分割で右へ送る behavior のノード名が 16 バイトに収まること。**

    2026-10-15 の監査で見つかった。`behavior_stick_recal.c` の冒頭が
    「ノード名は 15 文字以内にすること」を**命綱**として挙げているのに、
    機械で見ていなかった。

    根拠（ZMK のソースで確認）: `app/include/zmk/split/transport/types.h` の
    `char behavior_dev[16]`。**NUL 込みなので実質 15 文字**。
    超えると切り詰められ、**右で behavior が見つからず黙って動かない。**
    ビルドも CI も緑のまま。
    """
    km = (ROOT / "config/boards/shields/hhkb_split/hhkb_split.keymap").read_text()

    # keymap の behaviors ブロックで定義しているノード（label: name { ... }）
    names = set(re.findall(r"^\s*(\w+)\s*:\s*(\w+)\s*\{", km, re.M))
    assert names, "keymap からノード名が 1 つも読めない"

    LIMIT = 15  # behavior_dev[16] の NUL ぶんを引く
    too_long = sorted({n for _, n in names if len(n) > LIMIT})
    assert not too_long, (
        f"ノード名が {LIMIT} 文字を超えている: {too_long}。"
        "**分割で右へ送るとき切り詰められ、右で見つからない**"
        "（behavior_dev[16]）")


def test_this_repository_is_registered_as_a_zmk_module():
    """`zephyr/module.yml` が無いと、firmware/ は**まるごとビルドされない**。

    ZMK 公式の再利用ワークフローは、これがあるときだけ
    `-DZMK_EXTRA_MODULES=<リポジトリ直下>` を付ける。
    消えると driver も停止機能も静かに消え、ビルドは緑のまま。
    """
    import yaml

    mod = yaml.safe_load((ROOT / "zephyr/module.yml").read_text())
    assert mod["build"]["cmake"] == "firmware"
    assert mod["build"]["kconfig"] == "firmware/Kconfig"
    assert mod["build"]["settings"]["dts_root"] == "firmware", \
        "dts_root が無いと hhkb,battery-alkaline のバインディングが見つからない"
    for path in ("firmware/CMakeLists.txt", "firmware/Kconfig",
                 "firmware/drivers/battery_alkaline.c",
                 "firmware/src/low_battery_off.c",
                 "firmware/src/status_led.c",
                 "firmware/dts/bindings/sensor/hhkb,battery-alkaline.yaml"):
        assert (ROOT / path).exists(), f"{path} が無い"


def test_the_status_led_is_actually_compiled_in():
    """**設定しただけで効いていない、を防ぐ。**

    LED が光るには **3 つが揃わないといけない**:
      1. firmware/src/status_led.c がある
      2. CMakeLists.txt が CONFIG_HHKB_STATUS_LED で**それを足している**
      3. シールドの .conf が =y にしている

    どれが欠けても**ビルドは通り、CI は緑のまま、LED だけ死ぬ**。
    2 を書き忘れる形は、この案件で battery_alkaline.c でも起きかけた。

    **実際にビルドが通るか**（led0 のエイリアスが実在するか・ヘッダ名・
    リンク）は手元では見られない。GitHub Actions の ZMK ビルドが唯一の確認。
    """
    cmake = (ROOT / "firmware/CMakeLists.txt").read_text()
    assert "CONFIG_HHKB_STATUS_LED" in cmake, \
        "CMakeLists.txt が status_led.c を足していない（=y にしても光らない）"
    assert "src/status_led.c" in cmake

    assert "config HHKB_STATUS_LED" in (ROOT / "firmware/Kconfig").read_text(), \
        "Kconfig に symbol が無いと、.conf の =y は無言で捨てられる"

    # **本番と、実際に試す治具の両方**で有効になっていること。
    for shield, names in (
            ("hhkb_split", ("hhkb_split_left.conf", "hhkb_split_right.conf")),
            ("proto_split", ("proto_split_left.conf", "proto_split_right.conf")),
    ):
        for name in names:
            conf = ROOT / "config/boards/shields" / shield / name
            assert "CONFIG_HHKB_STATUS_LED=y" in conf.read_text(), \
                f"{name} で LED が有効になっていない"


def test_the_status_led_uses_only_public_zmk_api_for_peripheral_state():
    """**左手が右手の接続状態を、公開 API から取っていること。**

    central.c の peripherals[] は static で、zmk/split/central.h にも
    接続状態を返す関数は無い。使えるのは transport 層の
    get_status() だけで、これは STRUCT_SECTION_ITERABLE_NAMED 経由で
    列挙できる（2026-08-16 に上流を読んで確定）。

    **内部実装に手を伸ばすと、ZMK の更新で無言で壊れる。**
    ここが変わったら、決定記録を読み直すこと。
    """
    src = (ROOT / "firmware/src/status_led.c").read_text()
    assert "STRUCT_SECTION_FOREACH(zmk_split_transport_central" in src, \
        "左手が右手の接続状態を取る経路が変わっている"

    # **コメントを外してから見る。**この方針は文章でも説明しているので、
    # 素朴に grep すると自分の解説文に当たって落ちる（実際に落ちた）。
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    assert "peripherals[" not in code, \
        "central.c の内部 static に触っている（公開 API ではない）"


def test_the_recovery_flash_uses_the_colour_of_the_link_that_recovered():
    """**色に意味を持たせた以上、復帰の合図も同じ色でなければ意味が壊れる。**

    2026-08-16 に利用者の指摘:
    「左右間の接続に関するものが緑なのであれば、**左右接続の瞬間は
    緑点灯**であるべきでは？」

    当初は復帰の合図を一律 COLOR_BLUE にしていた。**分割リンクが復帰した
    のに青**では、自分で決めた「青＝ホスト／緑＝左右間」を自分で破っている。

    決定表: docs/hardware/decisions/2026-08-16-led-state-table.md
    """
    code = _strip_c_comments((ROOT / "firmware/src/status_led.c").read_text())

    # ⚠️ **描画は 2026-10-15 に status_led_core.h へ移した。**
    # 「どちらの系統が復帰したか」を積むのは .c 側（Zephyr の事象を見るので）、
    # 「積まれた色で出す」のは core 側。**両方を見る。**
    assert "announce_color = COLOR_GREEN" in code, "分割の復帰に緑を積んでいない"
    assert "announce_color = COLOR_BLUE" in code, "ホストの復帰に青を積んでいない"

    core = _strip_c_comments((ROOT / "firmware/src/status_led_core.h").read_text())
    m = re.search(r"case SLC_RECOVERED:(.*?)break;", core, re.S)
    assert m, "core に SLC_RECOVERED の描画が無い"
    body = m.group(1)
    assert "o.color = r->announce" in body, (
        "復帰の合図が『復帰した系統の色』になっていない。"
        "決め打ちの色は、緑＝左右間という取り決めを壊す")
    assert "r->announce = SLC_COLOR_OFF" in body, (
        "合図を出したあと消していない。**次の tick でも出続ける**")


def test_the_warning_survives_idle():
    """**未接続の警告が、30 秒の無操作で勝手に消えないこと。**

    2026-08-16 に利用者の指摘で直した。「点滅が消えるのが早すぎて
    気づけない」。当初 `activity != ZMK_ACTIVITY_ACTIVE` で一律に消して
    いたが、ZMK の idle は **30 秒無操作**（CONFIG_ZMK_IDLE_TIMEOUT の既定）。
    **放っておくといちばん見せたい警告が消える**という、警告灯として
    逆の挙動だった。

    sleep で消すのは正当（GPIO は状態を保持するので点けたまま寝ると
    垂れ流す）。**idle と sleep を区別すること。**

    ⚠️ **2026-10-15、この検査は一度「数えるだけ」になって検出力を失った。**
    判断が status_led_core.h へ移ったのに、`== ZMK_ACTIVITY_SLEEP` の
    **個数**を数える形のままだった。core を `!= SLC_ACTIVE` に戻す
    （＝まさにこの退行）を入れても 19 件すべて緑で通った。
    **「検査対象に入っていない部品は、検査していないのと同じ」**（CLAUDE.md）。
    → 判断が実際に在る場所（core）を名指しで見る形に直した。
    """
    src = (ROOT / "firmware/src/status_led.c").read_text()
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)

    assert "!= ZMK_ACTIVITY_ACTIVE" not in code, (
        "activity != ACTIVE で消している。**idle（30 秒）でも消えてしまう。**"
        "消すのは ZMK_ACTIVITY_SLEEP のときだけ")

    # **判断が在る場所を見る。**切り出しで core へ移った。
    core = (ROOT / "firmware/src/status_led_core.h").read_text()
    core = re.sub(r"/\*.*?\*/", "", core, flags=re.S)
    core = re.sub(r"//[^\n]*", "", core)
    assert "activity == SLC_SLEEP" in core, (
        "core が sleep 以外でも消している。**idle（30 秒）で警告が消える。**"
        "2026-08-16 に利用者の指摘で直した退行")
    assert "!= SLC_ACTIVE" not in core, (
        "core が `!= SLC_ACTIVE` で消している。idle も含んでしまう")

    # リスナ側（GPIO を実際に消す所）も sleep だけであること
    assert code.count("== ZMK_ACTIVITY_SLEEP") >= 1, (
        "リスナ側の sleep 判定が無い")


def test_the_peripheral_never_reports_a_host_connection():
    """**右にホストとの接続は無い。無いものを未接続として警告しない。**

    2026-08-16 に実機で露見。`if (!host_connected)` を役割で囲っておらず、
    **右でも評価されていた。**host_connected を更新するのはセントラル側の
    コードだけなので、右では永久に false のまま
    ＝ **キーが打てているのに青が点滅し続けた。**

    「左右で同じソースを使う」と決めた以上、**片側にしか無い概念は
    必ず #if で囲う**。囲い忘れは「変数が既定値のまま使われる」という
    静かな壊れ方をする（ビルドは通る・CI も緑）。
    """
    src = (ROOT / "firmware/src/status_led.c").read_text()
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)

    # host_connected を読み書きする行は、すべて CENTRAL の #if の中にあること。
    # #if / #endif の入れ子を追い、「いま ROLE_CENTRAL の中か」を持つ。
    stack = []  # 各 #if が ROLE_CENTRAL を条件に含むか
    for line in code.splitlines():
        s = line.strip()
        if s.startswith("#if"):
            stack.append("ZMK_SPLIT_ROLE_CENTRAL" in s)
        elif s.startswith("#endif"):
            if stack:
                stack.pop()
        elif "host_connected" in s:
            assert any(stack), (
                f"host_connected が役割の #if の外にある: {s!r}\n"
                "右でも評価され、永久に false のまま青が点滅し続ける")


def test_an_unusable_transport_counts_as_disconnected():
    """**「分からない」を「繋がっている」に倒さないこと。**

    2026-08-16 に実機で出たバグ。get_status() の available / enabled が
    偽のときに `continue` していたため、見るべき transport が 1 つも
    残らず、関数末尾の `return true`（＝全部繋がっている）に落ちていた。
    **右の電源を切っても左の緑が出ない**という形で露見した。

    available は「まだ settings が読めていない」、enabled は「止めている」で、
    **どちらも『繋がっている』ではない。**警告灯は安全側（未接続）に倒す。

    ここは「実機で 1 回踏んだ」ものなので、形で固定しておく。
    """
    src = (ROOT / "firmware/src/status_led.c").read_text()
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)

    # 左右とも、この判定を持っていること（片方だけ直すのを防ぐ）。
    # `if (!st.available || !st.enabled ...) { ... }` の中身を取る。
    guards = re.findall(
        r"if\s*\(!st\.available\s*\|\|\s*!st\.enabled[^)]*\)\s*\{([^}]*)\}", code)
    assert len(guards) == 2, (
        f"available/enabled の判定が {len(guards)} 箇所しかない。"
        "左（central）と右（peripheral）の両方に要る")

    # **1 箇所でも continue に戻したら落ちること**（この検査自体を
    # 故意に壊して確かめた。全件を個別に見ないと片側の退行を見逃す）
    for i, body in enumerate(guards):
        assert "continue" not in body, (
            f"{i + 1} 箇所目が continue。これは 2026-08-16 のバグそのもので、"
            "『判定材料なし』が『繋がっている』になる")
        # 未接続側に倒していること（LINK_DISCONNECTED か、ループを抜けて
        # connected=false を確定させる break のどちらか）
        assert ("LINK_DISCONNECTED" in body or "break" in body), (
            f"{i + 1} 箇所目が未接続へ倒していない")


def test_the_advertised_name_carries_the_profile_number():
    """広告名が「<名前>_n」になること（実機の HHKB-Hybrid_n の再現）。

    1. profile_name.c が積まれる（Kconfig・CMake・左の conf）
    2. 最初の起動の名前（CONFIG_BT_DEVICE_NAME）が「<名前>_1」と一致する。
       ずれると、初回だけ番号の無い名前で広告する
    3. 名前に "HHKB" を使わない（PFU の商標）
    """
    shield = ROOT / "config/boards/shields/hhkb_split"
    left = (shield / "hhkb_split_left.conf").read_text()
    right = (shield / "hhkb_split_right.conf").read_text()
    assert "CONFIG_HHKB_PROFILE_NAME=y" in left
    assert "config HHKB_PROFILE_NAME" in (ROOT / "firmware/Kconfig").read_text()
    assert "src/profile_name.c" in (ROOT / "firmware/CMakeLists.txt").read_text()

    kb = re.search(r'^CONFIG_ZMK_KEYBOARD_NAME="([^"]*)"', left, re.M).group(1)
    bt = re.search(r'^CONFIG_BT_DEVICE_NAME="([^"]*)"', left, re.M).group(1)
    assert bt == f"{kb}_1", (kb, bt)
    for conf in (left, right):
        name = re.search(r'^CONFIG_ZMK_KEYBOARD_NAME="([^"]*)"', conf, re.M).group(1)
        assert "HHKB" not in name.upper(), name

    src = (ROOT / "firmware/src/profile_name.c").read_text()
    assert '"%s_%d", CONFIG_ZMK_KEYBOARD_NAME, ev->index + 1' in src, \
        "番号は 1 始まり（ZMK の枠は 0 始まり）"


def test_each_profile_has_its_own_bluetooth_identity():
    """登録先ごとに別のアドレスで広告する仕掛けが、全部つながっていること。

    ZMK は全部の登録先で 1 つのアドレスを使う。名前の番号（SSKB_n）だけ
    変えると、切り替えのたびに全部のホストで名前が書き換わる（2026-12-13）。
    直すには ZMK 本体の ble.c に差分を当てるしかなく、**どこか 1 つ
    抜けると、何も変わらないまま緑のビルドが出る。**

    1. 左の conf で有効（拡張広告と識別子の数も）
    2. Kconfig・CMake にモジュール側の検査ファイルがある
    3. ワークフローが west update の後・ビルドの前に差分を当てる。
       差分だけ直して CI が回らないことがないよう、paths にも入っている
    4. 差分が ble.c の「識別子 0 番固定」を全部置き換え、モジュールが
       リンクで確かめる印を定義している
    """
    import yaml

    left = (SHIELD / "hhkb_split_left.conf").read_text()
    for line in ("CONFIG_HHKB_BLE_PROFILE_IDENTITY=y", "CONFIG_BT_EXT_ADV=y"):
        assert re.search(rf"^{re.escape(line)}$", left, re.M), line
    id_max = int(re.search(r"^CONFIG_BT_ID_MAX=(\d+)$", left, re.M).group(1))
    # ZMK_BLE_PROFILE_COUNT = BT_MAX_PAIRED（分割の左は既定 6）− 右手 1
    assert id_max >= 5, id_max
    right = (SHIELD / "hhkb_split_right.conf").read_text()
    assert "HHKB_BLE_PROFILE_IDENTITY" not in right, "右はホストと話さない"

    assert "config HHKB_BLE_PROFILE_IDENTITY" in (ROOT / "firmware/Kconfig").read_text()
    cmake = (ROOT / "firmware/CMakeLists.txt").read_text()
    assert "src/profile_identity.c" in cmake
    assert "OR CONFIG_HHKB_BLE_PROFILE_IDENTITY" in cmake, "zephyr_library() の条件にも要る"
    check = _strip_c_comments((ROOT / "firmware/src/profile_identity.c").read_text())
    assert "extern const int zmk_ble_hhkb_profile_identity_patched;" in check
    assert "CONFIG_BT_EXT_ADV" in check

    wf = yaml.safe_load((ROOT / ".github/workflows/build.yml").read_text())
    paths = wf[True]["push"]["paths"]  # yaml は `on:` を True と読む
    assert "patches/**" in paths
    steps = [st.get("name", "") for st in wf["jobs"]["build"]["steps"]]
    apply = steps.index("Apply ZMK patches")
    assert steps.index("West Update") < apply
    assert apply < next(i for i, n in enumerate(steps) if n.startswith("West Build"))
    run = wf["jobs"]["build"]["steps"][apply]["run"]
    assert "patches/zmk/*.patch" in run and "git -C zmk apply" in run
    assert "git -C zmk checkout -- ." in run, "キャッシュの zmk/ に前回の差分が残る"

    patch = (ROOT / "patches/zmk/0001-ble-one-identity-per-profile.patch").read_text()
    assert patch.startswith("diff --git a/app/src/ble.c b/app/src/ble.c")
    removed = [l for l in patch.splitlines() if l.startswith("-") and not l.startswith("---")]
    added = [l for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++")]
    # 公式の ble.c で BT_ID_DEFAULT を使う 9 か所（2026-12-13 の main）のうち、
    # 有向広告の 1 か所（ZMK 側で無効のまま）と全消去の 1 か所（#else に残す）を除く
    fixed = [l for l in removed if "BT_ID_DEFAULT" in l]
    assert len(fixed) >= 6, fixed
    for l in added:
        if "bt_conn_lookup_addr_le(" in l:
            assert "PROFILE_ID(" in l, l
    assert "+const int zmk_ble_hhkb_profile_identity_patched = 1;" in patch
    assert "bt_id_create(NULL, NULL)" in patch, "識別子を作る"
    assert ".id = PROFILE_ID(active_profile)" in patch, "広告を今の登録先の識別子で出す"
    # 2026-12-13 の最初の版は起動直後に止まった。重い起動処理を main スレッド
    # （settings_load の中）でやらず、system workqueue に回す
    assert "+    k_work_reschedule(&profile_identity_startup_work, K_NO_WAIT);" in patch
    # 2 番目の版は workqueue の上で設定の鍵を待って止まった（デッドロック）。
    # settings_load は commit の間ずっと鍵を握り、その commit が HCI 命令を出す。
    # HCI 命令は system workqueue が送る。だから鍵は待たずに覗くだけ（K_NO_WAIT）
    startup = patch.split("+static void profile_identity_startup(struct k_work *work) {", 1)[1].split("\n+}\n", 1)[0]
    assert "k_mutex_lock(&settings_lock, K_NO_WAIT)" in startup
    assert "K_FOREVER" not in startup
    lock_at = startup.index("settings_lock")
    assert lock_at < startup.index("ensure_profile_identities()"), "設定の読み込みが終わってから識別子を作る"
    startup = patch.split("static int zmk_ble_complete_startup(void) {", 1)[1]
    assert "ensure_profile_identities()" not in startup.split("SYS_INIT", 1)[0], \
        "識別子の作成が settings の commit（main スレッド）に戻っている"


def test_a_firmware_that_crashes_on_boot_drops_into_the_bootloader():
    """起動のたびに落ちるファームから、分解せずに戻れること（boot_guard.c）。

    2026-12-13、起動直後に止まる版を焼き、底板を開けてリセットで戻した。

    1. 左の conf で有効。Kconfig・CMake にある
    2. 致命的なエラーで止まらず再起動する（k_sys_fatal_error_handler を差し替え）
    3. 回数の置き場は GPREGRET2。GPREGRET はブートローダーと ZMK の書き込みモードの印
    4. 書き込みモードへの入り方は &bootloader と同じ（bootmode_set → WARM）
    5. 試験版（わざと落ちる版）が build.yaml にある
    """
    import yaml

    left = (SHIELD / "hhkb_split_left.conf").read_text()
    assert re.search(r"^CONFIG_HHKB_BOOT_GUARD=y$", left, re.M)
    assert "config HHKB_BOOT_GUARD" in (ROOT / "firmware/Kconfig").read_text()
    cmake = (ROOT / "firmware/CMakeLists.txt").read_text()
    assert "src/boot_guard.c" in cmake and "OR CONFIG_HHKB_BOOT_GUARD" in cmake

    src = _strip_c_comments((ROOT / "firmware/src/boot_guard.c").read_text())
    assert "void k_sys_fatal_error_handler(unsigned int reason, const struct arch_esf *esf)" in src
    handler = src.split("void k_sys_fatal_error_handler", 1)[1].split("\n}\n", 1)[0]
    assert "sys_reboot(" in handler, "止まったままにしない"
    assert "NRF_POWER->GPREGRET2" in src
    assert not re.search(r"GPREGRET\b(?!2)", src), "GPREGRET はブートローダーの印"
    assert "bootmode_set(BOOT_MODE_TYPE_BOOTLOADER)" in src
    assert "sys_reboot(SYS_REBOOT_WARM)" in src

    build = yaml.safe_load((ROOT / "build.yaml").read_text())
    selftest = [e for e in build["include"]
                if "CONFIG_HHKB_BOOT_GUARD_SELFTEST=y" in (e.get("cmake-args") or "")]
    assert len(selftest) == 1, selftest
    assert selftest[0]["shield"].split()[0] == "hhkb_split_left"

    # 6. ログ版だけ、スレッドで落ちたら再起動を遅らせてログを流しきる。
    #    LOG_PANIC を先に呼ぶと後回しのログ処理が止まり、USB へ何も出ない
    delayed = handler.split("#if CONFIG_HHKB_BOOT_GUARD_REBOOT_DELAY_S > 0", 1)[1].split("#endif", 1)[0]
    assert "return;" in delayed and "LOG_PANIC" not in delayed
    assert "k_timer_start(&delayed_reboot_timer" in delayed
    assert "k_is_in_isr" not in delayed, "障害の例外の中では常に真。xPSR の IPSR で見る"
    healthy = src.split("static void healthy_work_cb", 1)[1].split("\n}\n", 1)[0]
    assert "crashed" in healthy, "落ちて再起動待ちのあいだに回数を 0 に戻すと、書き込みモードに辿り着かない"
    with_delay = [e for e in build["include"]
                  if "CONFIG_HHKB_BOOT_GUARD_REBOOT_DELAY_S=" in (e.get("cmake-args") or "")]
    assert with_delay and all(e.get("snippet") == "zmk-usb-logging" for e in with_delay), \
        "遅らせるのはログを USB で読む版だけ"


def test_the_zmk_config_validator_passes():
    """ZMK 設定の静的検査（check_zmk_config.py）が通ること。

    この検証器は shields_list_contains の綴りずれなど**ビルドが無言で
    無視する失敗**を捕まえるために書かれたのに、どこからも呼ばれておらず、
    settings_reset（ZMK 本体のシールド）を誤検出して exit 1 のまま
    放置されていた（2026-08-13 に発見）。検査対象に入っていない検査器は、
    無いのと同じ。ここで毎回回す。
    """
    import contextlib
    import io

    import check_zmk_config

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = check_zmk_config.main()
    assert rc == 0, buf.getvalue()


def _low_battery_gate():
    """low_battery_off.c の low_battery_check() の中の、USB の門の塊（#if 〜 #endif）と、その後ろの本文を返す。"""
    src = (ROOT / "firmware/src/low_battery_off.c").read_text()
    body = src[src.index("static void low_battery_check("):]
    m = re.search(r"#if\s+(.+?)\n(.*?)#endif", body, re.S)
    assert m, "low_battery_check の中に #if 〜 #endif の門が無い"
    return m.group(1).strip(), m.group(2), body[m.end():], body[:m.start()]


def test_low_battery_gate_also_covers_the_peripheral_half():
    """電池の打ち止めの「USB 給電中は判定しない」が、右（ペリフェラル）でも効く条件で切られていること。

    右は ZMK の Kconfig の依存で CONFIG_ZMK_USB が n になる。CONFIG_ZMK_USB で切ると右では門が消え、
    USB だけで給電すると（計算上）約 2 分で soft off する（2026-10-06 に CI の .config で確認）。
    ZMK 自身（app/src/activity.c）と同じ CONFIG_USB_DEVICE_STACK で切る。

    文字列の個数だけを数える版は、門の中身を空にしても・条件を反転しても通った（2026-10-09 の点検）。
    門の「条件・中身・位置」を見る。"""
    cond, inner, after, before = _low_battery_gate()
    assert cond == "IS_ENABLED(CONFIG_USB_DEVICE_STACK)", cond            # && 0 や ZMK_USB の併記を許さない
    code = re.sub(r"/\*.*?\*/", "", inner, flags=re.S)
    assert re.search(r"if\s*\(\s*zmk_usb_is_powered\(\)\s*\)\s*\{", code), code   # 反転（!）していない
    # **数え直して、判定せずに戻る。**
    # ⚠️ 2026-10-15 に判定を low_battery_core.h へ切り出したので、
    # リセットは `consecutive = 0;` ではなく **core の呼び出し**になった
    # （usb_powered=true を渡すと core が数えを 0 に戻す）。
    assert re.search(r"lbc_step\s*\(\s*&\w+\s*,\s*true\s*,", code), code
    assert "return;" in code
    assert "sensor_channel_get" in after and "sensor_channel_get" not in before   # 電圧を読むより前にある
    src = (ROOT / "firmware/src/low_battery_off.c").read_text()
    assert re.search(r"#if IS_ENABLED\(CONFIG_USB_DEVICE_STACK\)\n#include <zmk/usb.h>", src)


@pytest.mark.parametrize("old,new", [
    ("if (zmk_usb_is_powered()) {", "if (!zmk_usb_is_powered()) {"),
    ("#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)\n    if", "#if IS_ENABLED(CONFIG_USB_DEVICE_STACK) && 0\n    if"),
    ("#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)\n    if", "#if IS_ENABLED(CONFIG_ZMK_USB)\n    if"),
    # 門の中身を空にする（core を呼ばずに素通り）
    ("(void)lbc_step(&lbc, true, false, 0, EMPTY_MV,\n                       CONFIG_HHKB_LOW_BATTERY_SOFT_OFF_SAMPLES);\n        return;\n", ""),
])
def test_the_gate_check_notices_a_broken_gate(old, new, monkeypatch, tmp_path):
    """上の検査が、門を壊すと本当に落ちること。"""
    p = ROOT / "firmware/src/low_battery_off.c"
    src = p.read_text()
    assert old in src
    broken = tmp_path / "firmware/src"; broken.mkdir(parents=True)
    (broken / "low_battery_off.c").write_text(src.replace(old, new, 1))
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    with pytest.raises(AssertionError):
        test_low_battery_gate_also_covers_the_peripheral_half()
