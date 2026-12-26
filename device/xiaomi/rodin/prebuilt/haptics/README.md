# rodin recovery haptics

The SIH6887 haptic driver (`si_haptic.ko`) probes at I²C address `0-006b` and
creates its sysfs controls under
`/sys/bus/i2c/drivers/sih_haptic_688X/0-006b/` (`duration`, `activate`).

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

`twrp`'s stock vibrator code uses `/sys/class/leds/vibrator/` and
`/sys/class/timed_output/vibrator/`; the workflow leaves that code unchanged
and only loads the stock `si_haptic.ko` module.
