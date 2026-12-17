# rodin recovery haptics

The SIH6887 haptic driver (`si_haptic.ko`) probes at I²C address `0-006b` and
creates its sysfs controls under
`/sys/bus/i2c/drivers/sih_haptic_688X/0-006b/` (`duration`, `activate`,
`effect_id`, `gain`).

The stock driver requests `aw8697_haptic.bin` from `/vendor/firmware`. Without
that RAM waveform the probe logs `Direct firmware load for aw8697_haptic.bin
failed with error -2` and the driver cannot drive the motor. The firmware here
is the stock 5642-byte file extracted read-only from the device:

- `firmware/aw8697_haptic.bin`, SHA-256
  `7d331b2295fb098f521453382dab3011d442ae08f0aca1d1a680334ea92914b7`

It is packaged into `recovery/root/vendor/firmware/aw8697_haptic.bin` by
`device.mk` and copied into the recovery ramdisk; it is never loaded into a
normal Android boot partition. The `si_haptic.ko` module used by the build is
the tracked `prebuilt/modules/si_haptic.ko`; the loader waits for the driver's
`activate` node before marking `vendor.rodin.haptics.ready=1`.

`twrp`'s stock vibrator code only knows `/sys/class/leds/vibrator/` and
`/sys/class/timed_output/vibrator/`. The workflow applies
`tools/patch-orangefox-recovery.py` to the pinned recovery tree to add the
SIH6887 sysfs path with a calibrated pulse/gain. This is a working-tree patch;
the pinned upstream commit ID is unchanged.
