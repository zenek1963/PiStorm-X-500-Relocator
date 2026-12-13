# PiStorm X 500 Relocator · BETA Rev. 1.2

[Polski](README.md) · **English**

**Prototype for testing** · Amiga 500

The offset GPIO connector moves the Raspberry Pi to the right. The board uses an AMS1117-3.3 regulator.

## Files for this revision

- [KiCad project](Source/KiCad/PistormX500_Relocator.kicad_pro)
- [Gerbers and drill files](Source/JLCPCB_20261130/PCB/PistormX500_Relokator_Gerber.zip)
- [Original release ZIP](https://github.com/zenek1963/PiStorm-X-500-Relocator/releases/download/rev-1.2/PiStormX500_Relocator_BETA_REV1_2_AMS1117_Projekt.zip)
- [Interactive bill of materials (HTML)](Source/iBOM/PistormX500_Relokator_REV1_2_iBOM.html)

## Before testing

In the A500 mounting view, CPU pin 1 is at the lower right. Ask the fabricator to review the 0.10 mm annular ring on the 64 J1 pads. Check the Pi position against the orientation drawing and in the enclosure.

Open the KiCad project in `Source`, keeping its folder structure and local libraries together. For board fabrication, select this revision’s Gerber/Excellon file.

In your test report, include the Amiga model, board revision, configuration and observed result. Include the Raspberry Pi model and software version as well.

## Source material

[Original revision documentation (Polish)](Source/00_CZYTAJ_AMS1117_PL.txt) · [Browse all original files](Source) · [Release and assets](https://github.com/zenek1963/PiStorm-X-500-Relocator/releases/tag/rev-1.2)
