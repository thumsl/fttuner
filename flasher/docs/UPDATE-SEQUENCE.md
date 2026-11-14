# FT Manager's update procedure (5.72) and how ftflash follows it

Source: the update form of `FTManager.exe` (obfuscated; excerpts with the call proxies resolved
are in `reference/`) and `FTManager_USB.Device` (`decompiled/FTManager_USB/FTManager_USB/Device.cs`,
not obfuscated). `tools/reverse/proxymap.py` produces the excerpts. They are FuelTech's code, so
`reference/` is not in the repository, like `decompiled/` itself: make them where they are needed.

`pins(reset, ECU, DASH, USB)` below is `Device.BootloaderEnterState`: a request to the USB bridge
chip saying which processors should start in their bootloader, and whether to reset the two
PowerPC processors now. After a confirmed pin change FT Manager waits 2 s and reopens the USB link;
an unconfirmed one is repeated up to five times, 2.15 s apart.

Sections 1 to 6 describe FT Manager. Section 7 lists every place where ftflash does something
else, section 8 what the simulator assumes about real hardware.

## 1. Connecting (`reference/03`, `05`, `06`)

1. Ask the firmware for its status (`GetStatusInfo`). It gives product, versions, bootloader
   versions, language, serial.
2. Language to install = the unit's language setting (0 PT, 1 EN, 2 ES); the PC program's own
   language only if the unit has none. Firmware file = the bundled file for the unit's product.
3. Ask the bridge chip for its status on the second endpoint pair (version, processor type, USB
   voltage). Images listed for the update: those whose language list contains the language, minus
   bridge images built for a different bridge processor.

If the firmware does not answer, FT Manager asks the bootloaders of the engine processor and the
display to identify themselves. If the engine's does not, it asks the bridge's bootloader, and if
that is silent too, the bridge for a status (a bridge that is running its bootloader-update program
answers that request). Language and product come from whichever answered. If nothing answers at
all it sends `pins(1,1,1,0)` once, waits a second and looks again.

## 2. The Update button (`reference/04`) and the maps (`reference/01`, `10`, `12`)

| Situation                                                    | What FT Manager does                    |
|--------------------------------------------------------------|-----------------------------------------|
| unit's version is newer than the file                        | asks, then updates **with factory reset** |
| unit's compatibility version is in the beta list             | asks, then updates **with factory reset** |
| file's product variant differs from the unit's               | updates **with factory reset**, no question |
| firmware not answering                                       | "recovery": assumes update mode, skips step 3.2 |
| otherwise                                                    | normal update, maps kept                |

At the start of the worker, whenever the firmware answers, FT Manager knows its map format (it has
a converter for the unit's compatibility version) and that version is not in the beta list, it
reads every map slot and saves each configured one as an `.ftm` file. That includes the downgrade
and product-variant cases, whose factory reset then erases the maps. Slots that still carry the
"setup wizard to be run" flag (never configured) are not saved. The number of slots read is
`Device.Adjust_Max_Count`: 1 for product variant 800, 3 for compatibility versions above 170, 4
from 158 up, otherwise 5. (It takes the compatibility version for this from the real-time packet,
so with no packet received it reads 5.)

If the map in use is in slot 4 or 5, FT Manager then **moves it**: it writes that map into the
lowest of the first two slots that still carries the wizard flag, or into slot 3 if neither does,
selects it there (`SetActiveAdjust`) and waits 3 s. A failed write is not noticed; the update goes
on. Which slot is in use it takes from the last real-time packet the firmware has sent on its own
(`RealTimeValues.UpdateRealTime`, field `ActiveAdjust`, `reference/12`). The field's position
depends on the packet's layout version; versions other than 1 to 14 are read as the oldest layout.
The condition is the slot number alone, whatever the number of slots.

## 3. The worker (`reference/01`)

1. Status, and the maps as above.
2. `pins(1,1,1,0)`: both PowerPC processors into their bootloaders.
3. For each listed **bridge** image, in file order: bridge status, low-voltage warning (bridge
   newer than 2.00 and below 4.5 V), then the bridge routine (section 5) if the bridge is an ARM
   type matching the image. PIC18 bridge images are never written by this form. Without a status
   reply nothing is written: the comparison of processor types fails, the image is offered for
   retry twice (the status is not asked for again), and the update ends with the unit left in
   update mode. A bridge routine that ends without success but without an error is repeated
   without limit and without a question.
4. Identify the engine bootloader (`BootloaderGetID(ECU)`); if it does not answer, the user is
   asked whether to try once more. Its product id must equal the file's.
5. For each listed **engine/display** image, in file order: the processor routine (section 4).
   A failed image is offered for retry twice.
6. `SetGeralVersion`: write the file's version and the bootloader-reported language.
7. Only for serial-locked files: if the serial matches, reset the language setting.
8. If a factory reset was decided: write `FF FF` to settings memory address 37 (the result is
   not checked).
9. `pins(1,0,0,0)`: restart both processors normally. Then wait, in rounds of 100 ms and for at
   most 60 s, until the "firmware is starting" flag is clear (after a factory reset: not before
   22 rounds, 2.2 s). The firmware's start-up messages set that flag and its broadcast clears
   it; if it is still clear from before the update, the wait ends after the first round. Then
   300 ms more, then the status is read once (`GetStatusInfo`, which repeats its request up to
   ten times).
10. Only for serial-locked files: read the serial from the running firmware; if it matches, reset
    the language setting again, restart once more and read the status.

## 4. One engine/display image (`reference/07`, `02`, `09`, `11`)

1. Sleep `StartDelay` (300 ms). Identify that processor's bootloader.
2. Bootloader-updater image and the bootloader is already at least that version: done, skip.
3. Checksum slot: `0xFFC00` for the engine processor (bootloader below 2.00), `0x1FFC00` for the
   display processor. The image must end at or before slot + 1024.
4. Erase from the image start to slot + 1024 (`BootloaderErase`, pages 0..4 on the engine
   processor, 0..5 on the display). After each page: progress to the PC, and
   `BootloaderSetProgress(processor, erase, percent)` to the display processor, then 1 ms.
5. Write with `BootloaderWriteCompareELF` (1024-byte lines, the bootloader compares each one).
   After each line: progress and `BootloaderSetProgress(processor, write, percent)`, then 1 ms.
   A line that fails more than 5 times in a row gets its page erased and written again from the
   page start; more than 10 times in a row fails the image. Lines that succeed in between reset
   the count, so a line that never programs has its page erased again and again without end.
6. Write the image's 1024-byte checksum block to the slot (`BootloaderWriteCRC`).
7. Not for updater images: ask the bootloader for the checksum of the image range
   (`BootloaderCalcRangeCRC`) and compare with the file: `Crc32` for the engine processor,
   `Crc32_Inv` for the display (and for everything on an FT450).
8. Sleep `EndDelay` (300 ms; 3000 ms for updater images).
9. Updater images only. Start the program: engine: `pins(1,0,1,0)`; display: `pins(1,0,0,0)`
   **sent twice**. Wait 10 s. Then poll `GetStatusInfo(processor)` with 50 ms between polls:
   erasing / writing / verifying = keep waiting; finished = done (after one more 50 ms pause);
   any other state = fail. A poll without an answer (ten unanswered requests, 2 s) adds one to a
   counter, and above 5 the loop is left as if finished. That counter is the same one the progress
   animation advances on every answered poll (0 to 10, wrapping), so between one and six silent
   polls are enough. Finally `pins(1,1,1,0)` to return to update mode. Whether the bootloader
   actually changed is not checked.

## 5. One bridge image (`reference/08`)

1. Sleep `StartDelay`. `BootloaderGetID(USB)`. No answer (bridge is not in its bootloader) and
   the bridge's version is at least the image's: skip.
2. Sleep `StartDelay`. `pins(0,1,1,1)`: bridge into its own bootloader, no reset.
3. Erase the image's range (2048-byte pages), then write it 64 bytes at a time, each line written
   (`WriteLine`) and compared (`CompareLine`).
4. Store the image's `Crc16` at address 129032 (`BootloaderWriteMemory`, internal flash). Ask for
   the range checksum and compare with `Crc16`.
5. Updater image: `pins(0,1,1,0)` to run it, wait 2.5 s, then poll `GetStatusInfo(USB)` with 50 ms
   between polls until it reports "finished" (no limit on unanswered polls; any state other than
   erasing / writing / verifying / finished fails the image), then `pins(0,1,1,1)`.
6. `pins(0,1,1,0)`: leave the bridge's bootloader. Sleep `EndDelay`.
7. Check the bridge is back: after an updater image `GetStatusInfo(USB)` must answer; after
   bridge firmware `BootloaderGetID(ECU)` must answer through it.

## 6. Things that look odd and are reproduced on purpose

- Every USB write is at most 128 bytes (`MyUsb.USB_WRITE_DATA_SIZE`), so one 1035-byte line packet
  is nine transfers.
- Page numbers come from `BootloaderUtils.GetPage` exactly, including its results for addresses at
  the edges of its table. What a page number means is up to the bootloader.
- The erase covers more than the image (up to the end of the checksum slot).
- `BootloaderErase` reports completion one extra time, which sends one extra progress message.
- The display's bootloader updater is started with two identical pin changes about 2.2 s apart.

## 7. Where ftflash deliberately differs

### Looking at the unit

- A status reply counts as "the firmware is running" only if it names a valid product and does
  not report a bootloader-update state. If the firmware has not answered the first ten requests
  but answers a little later (ignition just switched on), the unit is still treated as running,
  with every check below. FT Manager would treat that unit as a recovery case.
- A unit that answers nothing at all is refused with a hint about the ignition. Only on request
  (`--force-recover`) does ftflash do what FT Manager does by itself, send `pins(1,1,1,0)`; and
  first it listens for 60 s in case the firmware is merely slow to start.
- A processor running a bootloader-update program that ended in an error is left alone, and the
  update refused.
- What the owner confirms is what is done: when the update starts the unit is looked at again,
  and if anything that matters differs (how it answers, versions, map slot in use, factory reset,
  language, what would be written) it does not start.

### Before anything is changed

- It refuses the factory-reset situations of section 2 unless told to proceed, instead of asking
  (or not asking) and wiping the maps. For a unit found in update mode it recognises a downgrade
  and a variant mismatch from the engine bootloader's identity (which still carries the version
  the unit was on) and applies the same rule; beta firmware cannot be recognised there. FT
  Manager does no factory reset at all when it resumes.
- Instead of decoding map slots it saves a raw copy of the settings memory (the same 249,856
  bytes FT Manager's own "backup" function reads). It therefore has no `.ftm` files to offer and
  **cannot move the active map**. It reads the slot in use from the firmware's real-time packets:
  it discards what is already waiting, listens for 2 s, and if nothing comes sends the "broadcast
  on" request FT Manager sends after its own backups and listens again. It refuses when that
  slot is 4 or 5 (like FT Manager, by the slot number alone), and when a unit with more than
  three slots (counted from the status reply's compatibility version) does not report its slot,
  unless the owner states that the map in use is in slot 1 to 3. Layout versions FT Manager does
  not know count as "not reported" instead of being read as the oldest layout. None of this
  applies when a factory reset erases the maps anyway.
- More refusals: the unit already runs the file's version; bootloaders older than 1.60 (the
  separate write-then-compare path); products other than FT550 / FT550 LITE; files locked to one
  serial number (steps 3.7 and 3.10 are not implemented); modules on the CAN network; a unit
  without a valid language setting unless a language is given; a bridge that does not answer
  its status request; a backup folder that cannot be written.
- The low-voltage check is made once, at the start, and is a refusal unless explicitly accepted
  (FT Manager asks before each bridge image).
- **Nothing is reset during the first 25 s after first contact** (time spent at the confirmation
  question counts). In that time, and for as long as any of them reports a bootloader rewrite,
  all three processors are asked for their status again and again. A rewrite that an earlier,
  interrupted run started can still be going on while the engine firmware answers normally,
  and whether a processor answers at all while it rewrites is not known; 25 s is longer than FT
  Manager itself ever waits for one (10 s, then at most six unanswered polls). FT Manager does
  not look.

### While updating

- It waits three times longer for each reply before resending, and discards late replies after
  a timeout, after a USB error and at the start of a session. A request that goes unanswered
  therefore takes three times as long as in FT Manager: the ten identify requests to a bridge
  that is running its firmware take about 6 s instead of 2 s.
- No bridge status reply (section 3, step 3): like FT Manager it writes nothing to the bridge,
  but it does not retry and, if the unit was running when it started, restarts it. Nothing has
  been written to the engine or display processor at that point. The same applies when the
  engine bootloader does not identify itself (it is asked twice, without a question) or reports
  another product (step 3.4), where FT Manager leaves the unit sitting in update mode.
- A failed image is retried twice automatically rather than after a question; a bridge routine
  that ends without success counts as a failed attempt. Not retried at all: a processor of an
  unexpected type, an image that would run into the checksum slot, and **any image whose
  bootloader-update program has been started**, because writing it again begins with resetting
  a processor that may be in the middle of its rewrite.
- A line that still does not program after three rounds of erasing its page and writing it
  again fails the image (section 4, step 5: FT Manager goes on for ever).
- Starting an updater program: the pin change is sent once. If it is not confirmed, the
  processor is asked for its status and then, if silent, to identify itself as a bootloader.
  Only a processor that still answers as a bootloader gets the request a second time; otherwise
  the program is taken to be running. The display's second request (section 4, step 9) is only
  sent after a confirmed first one, so that it still comes 2.15 s later and not into the rewrite.
  FT Manager repeats an unconfirmed request up to five times regardless.
- Waiting for an updater is capped at 10 minutes, and any reported state other than progress or
  success stops the update without another reset. Silence is taken as "finished" only after six
  unanswered polls in a row (about 39 s), where FT Manager needs between one and six, not
  necessarily in a row (2 to 12 s).
- After an engine or display updater has run, the bootloader is asked to identify itself again;
  if it still reports the old version the update goes on as with FT Manager, but says so.
- A factory-reset request that the unit does not confirm stops the update before the restart
  (FT Manager ignores the result).
- Reads are synchronous. FT Manager keeps a background read open on the main endpoint and never
  cancels it; here a read that times out is cancelled. With current libusb on current macOS that
  cancellation stays on the host side (no "clear halt" is sent to the unit); a reply lost in that
  instant is covered by the protocol's own retries.

### Resuming

- FT Manager skips step 3.2 and uses whatever state the unit is in. ftflash watches the unit
  as described above, sends `pins(1,1,1,0)` again, and re-checks product, language and the
  factory-reset question from the engine bootloader before any write (for a unit whose engine
  bootloader already identifies itself, before anything is sent at all).
- A bridge without working firmware (sitting in its bootloader, or running a finished
  bootloader-update program with nothing else reachable) is repaired first: put into its
  bootloader if it is not there, asked to identify itself, product checked, images written. A
  bridge in its bootloader that does not answer the status request still gets the images that
  match the processor type of its identity; that is the one case in which a bridge image is
  written without a status reply. In the repair, "the bridge reports the new version" is accepted
  in place of step 5.7's "the engine bootloader answers through it", because the processors
  behind such a bridge may be running firmware instead of waiting in update mode.
- If the unit's firmware answers behind the repaired bridge, the run restarts the unit
  (`pins(1,0,0,0)`, which also releases the boot pins the bridge routine leaves set) and ends
  there: nothing about that firmware has been looked at, backed up or confirmed, so the update
  proper is a run of its own. If the processors are waiting in update mode instead, the
  interrupted update goes on in the same run.

### At the end

- It listens for a broadcast that arrives after the restart (FT Manager's flag can still be
  clear from before, see step 3.9), then waits the same 300 ms and asks for the status once.
  Like FT Manager it does not fail if the unit is slow to answer or reports an unexpected
  version; it says so.

## 8. What the simulator assumes

The virtual ECU (`ftflash/sim/ecu.py`) is checked against FuelTech's code for the protocol, but its
model of the processors is inference:

- A processor starts its firmware only if its flash holds exactly one of the file's images with
  that image's checksum block in the slot; otherwise it stays in its bootloader.
- The range checksum is answered from the file (the real value is over unscrambled contents).
- Flash lines can be programmed once per erase; rewriting identical data is accepted.
- A bootloader-updater program idles for 4 s, rewrites for about 5 s, and a reset or power cut
  during the rewrite destroys the processor. The 4 s is not known; it has to be more than the
  2.2 s between FT Manager's two pin changes. It answers status requests from its first moment
  and throughout (FT Manager asks only after 10 s), reporting "verifying" while it idles; one
  that finds the bootloader already current reports "finished" at once. The tests also run the
  tool against updaters that are slower, that answer nothing at first, and that answer nothing
  while they erase and write.
- The bridge's own bootloader answers the bridge status request and forwards nothing to the
  other processors. A bridge running its bootloader-update program forwards traffic like its
  firmware does; the tests also cover one that does not.
- Boot pins return to "run the firmware" when the unit loses power.
- The running firmware sends a real-time packet along with every broadcast packet, without being
  asked, and stops when the broadcast is switched off. FT Manager never requests these packets,
  so they must arrive unasked; when and how often is not known. Only the three fields FT Manager's
  updater path reads (layout version, active slot, compatibility version) are modelled, and
  FuelTech's parser is run against them in the tests.
- After a restart the firmware broadcasts again even if the broadcast had been switched off.
- The display and the bridge do not answer a status request while they run their normal firmware.
