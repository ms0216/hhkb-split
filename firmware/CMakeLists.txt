# ZMK のヘッダ（zmk/pm.h・zmk/event_manager.h など）は **zmk/app/include** に
# あり、ZMK 側は target_include_directories(app PRIVATE include) で
# **自分専用**に足している。モジュールからは見えないので明示的に足す。
#
# ⚠️ **基準を 2 回間違えた（2026-08-11）。**
#   1. `${ZEPHYR_ZMK_MODULE_DIR}` … **空になる。**ZMK のモジュールは
#      zmk/app/module にあり、その zephyr/module.yml に name: が無いので
#      ディレクトリ名から `module` と名付けられる（= ZEPHYR_MODULE_MODULE_DIR）。
#      結果 `-I/app/include` という実在しない絶対パスが渡り、
#      「zmk/event_manager.h: No such file or directory」で落ちた。
#   2. その ZEPHYR_MODULE_MODULE_DIR から `/../include` と辿るのは、
#      ZMK 側の配置に依存しすぎる。
#
# ZMK のビルドは必ず `west build -s zmk/app` なので、**CMAKE_SOURCE_DIR が
# zmk/app** になる（コンパイル行の -fmacro-prefix-map で確認した）。
zephyr_include_directories(${CMAKE_SOURCE_DIR}/include)

if(CONFIG_HHKB_BATTERY_ALKALINE OR CONFIG_HHKB_LOW_BATTERY_SOFT_OFF
   OR CONFIG_HHKB_STATUS_LED OR CONFIG_HHKB_PROFILE_NAME
   OR CONFIG_HHKB_BLE_PROFILE_IDENTITY OR CONFIG_HHKB_BOOT_GUARD
   OR CONFIG_HHKB_STICK_POD OR CONFIG_HHKB_BEHAVIOR_STICK_RECAL
   OR CONFIG_HHKB_ENCODER_GATED OR CONFIG_HHKB_INPUT_BUTTON_LATCH
   OR CONFIG_HHKB_BOOT_LAYER)
  zephyr_library()
  zephyr_library_sources_ifdef(CONFIG_HHKB_BATTERY_ALKALINE
                               drivers/battery_alkaline.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_LOW_BATTERY_SOFT_OFF
                               src/low_battery_off.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_STATUS_LED
                               src/status_led.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_PROFILE_NAME
                               src/profile_name.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_BLE_PROFILE_IDENTITY
                               src/profile_identity.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_BOOT_GUARD
                               src/boot_guard.c)
  # スティックポッド。**proto は Zephyr に依らない**（参照モデルとの突き合わせ用に
  # 普通の C コンパイラでも通る）。2 つで 1 組なので必ず一緒に足す。
  zephyr_library_sources_ifdef(CONFIG_HHKB_STICK_POD
                               drivers/stick_pod.c
                               drivers/stick_pod_proto.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_BEHAVIOR_STICK_RECAL
                               src/behavior_stick_recal.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_ENCODER_GATED
                               drivers/encoder_gated.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_INPUT_BUTTON_LATCH
                               src/input_button_latch.c)
  zephyr_library_sources_ifdef(CONFIG_HHKB_BOOT_LAYER
                               src/boot_layer.c)
endif()
