# Software UI simulator

The simulator renders current local UI code against a disposable device filesystem.
It uses the production SoftwareOperations backend and updater Git validation,
metadata fetch, staging/finalization, fast-update, and rollback functions. It runs
no target release code and uses no physical device or SSH connection.

Launch either native profile from this checkout. The first run creates the sandbox;
later runs preserve its installed version, staging files, and history:

```sh
./tools/software-ui --root /tmp/software-device --profile large
# Close it before switching profiles:
./tools/software-ui --root /tmp/software-device --profile small
```

Launching uses StarPilot's own host runtime and dependencies. Mouse clicks
and drags operate the normal UI widgets. The large profile includes the actual
StarPilot settings adapter, pagination, and live status dialog used on the device.

Add `--watch` to reload the UI after tracked or nonignored local files change:

```sh
./tools/software-ui --root /tmp/software-device --profile small --watch
```

Saves are debounced. Reloading preserves the sandbox's installed/prepared update
and creates a fresh worktree snapshot. An active check/download/install finishes
before the restart. Python and asset edits reload without a native rebuild;
native source or build/dependency changes rebuild as needed. A crashed UI waits
for your next edit and retries. Close the UI or press Ctrl+C to stop watching.

Each launch automatically publishes your local worktree to the sandbox's `testing`
branch. A clean worktree uses its exact HEAD. A dirty worktree gets a temporary
commit made with an isolated Git index in the sandbox, including staged and
unstaged edits, deleted files, and nonignored new files. Your source files, branch,
and index are unchanged. Relaunching unchanged dirty files reuses the snapshot.
Close and relaunch to capture further edits; no publish command is required.

Then click **Check for updates** and **Download**. Checking
fetches metadata only; downloading fetches and validates real Git objects and
prepares a separate tree. When ready, it automatically simulates the next boot, moving that tree
to `installed/`, retaining `previous/`. Restore uses the production Git rollback.
All files, receipts, Params, and preferences remain under the sandbox directory.

The installed checkout starts as a small valid fixture, then preserves whatever
you install across launches. The available update comes from your real worktree.
Snapshots reuse immutable source Git objects read-only; new commit objects live
in the sandbox. Keep the sandbox outside your source worktree.

For an extra test release while the UI is open, the optional helper creates a new
commit with the same snapshot files:

```sh
./tools/software-ui --root /tmp/software-device --publish "Another test release"
```

Only use disposable release data: normal updater clean/reset operations and tree
swaps are real inside this directory. The root must have the simulator marker;
existing unmarked or symlinked roots are rejected. One UI owns a sandbox at a time.

For automated interaction, use logical screen coordinates (large: 2160×1080;
small: 536×240). `state` reports the current dimensions, real backend state, and
large-profile rows. `worktreeSnapshot` identifies the source HEAD and temporary commit, when present.
Taps and drags go through the native mouse/touch event path.

```sh
./tools/software-ui state --root /tmp/software-device
./tools/software-ui screenshot --root /tmp/software-device /tmp/software-device/screen.png
./tools/software-ui tap --root /tmp/software-device 1900 197
./tools/software-ui drag --root /tmp/software-device 1600 500 700 500 --duration .5
./tools/software-ui quit --root /tmp/software-device
```

On a headless Linux host, launch the UI under `xvfb-run -a -s '-screen 0 2200x1200x24'`.
Control commands use a private Unix socket and can run while the host runtime is
locked by the UI. `--seconds 10` provides an automatic smoke-test exit.

Firmware flashing, hardware admission, and actual power cycling are simulated.
The fixture declares OS version `simulator`; a real release requiring another OS
exercises the updater's full preparation path. Automatic preferences are saved,
but periodic background checks are not run by this harness. Restart scheduling is removed.
