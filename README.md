# Local Coder

A private AI coding agent that runs on your own computer. You type a prompt; it reads your
project, writes and edits files, runs the code and fixes errors. The AI model runs locally, in an
engine that comes along. No other programs or accounts are needed. It works without internet; when
there is internet, it keeps itself current, unless you switch that off.

## Install

**Windows:** run `LocalCoder-Setup.exe`. `HOW-TO-INSTALL.txt` has the steps and help for problems.
Without the setup program, `install.bat` does the same with questions in a text window. To build
the setup program yourself, run `makensis setup.nsi` in `setup` ([NSIS](https://nsis.sourceforge.io)).

**Linux and Mac:** install [Python 3.9+](https://www.python.org/downloads/) and run `./install.sh`. The
page then offers to download the AI engine. To remove: `./install.sh --uninstall`.

To update, press **Updates** at the top of the page, or run the installer of the newer version. It turns
an older copy that is still running off first. Your settings stay.

**What is private to Local Coder.** On Windows, its own Python and its own AI engine
([Ollama](https://ollama.com), without its app) are plain files in `.local-coder\runtime` in your user folder.
They don't start with Windows and stop when you turn Local Coder off. An installed Ollama is not touched;
the models you have there are shared without taking up space twice, if they are on the same drive.

**Models.** Download and remove them in Settings, under **AI models**. With an RTX 4090 and 32 GB of memory:
`qwen3.6:27b` for the best quality (18 GB); `qwen3-coder:30b` is optional and faster (19 GB). Switch between
them at the top of the page.

## Use

Start it from the Start menu or desktop; projects go in Documents\Local Coder. Or choose a folder:

    start.bat C:\my-project                Windows
    ./start.sh ~/my-project                Mac and Linux
    python3 coder.py ~/my-project --cli    in the terminal instead of the browser

The page opens at http://127.0.0.1:8765. Everything below is under **Settings**.
The conversation is kept in memory only and is gone after you turn the program off.

**Pause** halts the work so that you can change the model or the settings, or free the graphics
card for something else. **Resume** goes on where it was, with the new settings. A command that is
running is finished first. Choosing another project folder needs **Stop**.

**Turn off** stops the program, its plug-ins and any running task, and takes the model off
the graphics card. **Restart** starts it afresh. After closing or turning it off, the Local Coder icon starts it
again; a copy that hangs is replaced after about 20 seconds. The model also leaves the card by itself after 10 minutes without use.

## Make it yours

In Settings, under **Make it yours**: its name, colour, how long answers are, how creative it is, and in your
own words how it should work. This steers the AI model; it does not train a new one.

- **LOCAL.md** in a project holds what it must know there: how to build and test, and the style. `/init`
  writes one. `AGENTS.md` and `CLAUDE.md` work too.
- **Commands** start with `/`. Built in: `/init`, `/plan`, `/review`, `/test`, `/explain`, `/commit`, `/compact`,
  `/clear` and `/help`. Add your own in Settings; they are text files in `.local-coder/commands`.
- **Plan first** lets it look and make a plan. Nothing is changed or run until you press **Carry out this plan**.
- For longer work it shows a **task list**, and it can send a **helper** with a memory of its own to look
  things up, which keeps the main chat short. A helper can only read.
- **Always allow this here** stops it asking about one exact command in one project folder. Risky commands
  still ask.

## Graphics card and processor

Under Settings you choose how much it may use, and see the current load:

| | Model on the graphics card | Processor cores |
|---|---|---|
| **Fast** | all of it, if it fits | all |
| **Balanced** | 75% | half |
| **Light** | 40% | a quarter |
| **Custom** | 0 to 100% | 5 to 100% |

- This decides where the work happens; it is not an exact limit on the load you see in Task
  Manager. The part that is not on the graphics card runs on the processor, which is much slower.
  With a 4090, **Fast** is best unless a game or another program needs the card.
- Below Fast, the 3D studio also gives other programs priority.
- To limit power and noise instead, lower the card's power limit, for example with
  `nvidia-smi -pl 300` in a terminal run as administrator.
- The status line shows the speed after each prompt and how much of the model is on the card.
- There is no limit on tokens, the length of an answer or the number of steps. An answer that fills
  the model's memory is continued by itself. When a chat gets very long, its oldest part is
  summarised, so details from it can get lost; the files in your project are always read fresh.
- Short prompts are fine: "make snake", "fix it", with typos, in any human language it knows. It
  fills in the rest and tells you what it chose.
- Attach files with the button, by dragging them onto the page or by pasting a picture. They go in
  `attachments` in your project. It reads code and text, PDF, Word, Excel, PowerPoint and
  OpenDocument files, and pictures if the model can see (`qwen3.6:27b` can). Scanned PDFs hold no
  text, so send those as pictures.
- **Choose folder** at the top sets where files are saved. The shortcut opens that folder again next
  time. The bot's own settings and backups stay in `.local-coder` in your user folder.
- Dark mode: press the button at the top. Settings can also follow the colours of the device. Each
  device remembers its own choice.
- If a single step does not fit, such as one very long file, it goes on by itself: in smaller parts,
  and with a memory that doubles up to what the model can do. That is slower, and lasts until you
  start a new chat.
- Every AI model has a limit to what it can keep in mind word for word. On a 24 GB card that is set
  to 32,768 tokens. Settings has larger sizes, up to what the model can do; they are slower as soon
  as they no longer fit on the graphics card.
- "Think before answering" is off for speed. Switch it on for hard problems.
- Every plug-in makes the instructions longer. Switch off those you don't use.

## 3D studio

Install it under Settings (about 1.5 GB). After that it works offline. Just ask, for example:

- *"Make a phone stand for a 9 mm thick phone, tilted 65 degrees."* It saves an STL file for your
  3D printer in `models`, with the script next to it, so you can ask for changes. It measures each
  model: size, weight, whether it stands up, and whether it needs supports.
- *"A 2 kg box slides down a 30 degree ramp, friction 0.3. How fast is it after 2 m?"* It simulates
  gravity, collisions, friction, bounce and air resistance, and you can replay the result in 3D.
  It covers solid objects, not liquids, cloth, breaking or bending.
- *"Make a foggy forest with a lake at sunrise."* You can walk through the land in the browser. Kinds:
  mountains, snow, hills, forest, coast, island, desert and canyon. `world.glb` holds the terrain
  for Blender, Unity, Unreal or Godot.
- *"Make a realistic picture of it, best quality."* Blender's Cycles calculates real light. The AI
  model leaves the graphics card while it renders, and comes back with your next prompt.

The AI can get a design wrong. Look at it in 3D before you print, and don't rely on it for parts
that must carry a load or keep someone safe.

## Staying up to date

New versions of Local Coder come from <https://github.com/Fearless96/Local-Coder>. Once a day it
looks at `VERSION` there. If that is higher, it downloads the main branch, runs its tests on your
computer, and installs it at the next start, or right away with the button in Settings. **Go back**
returns to the version before. If the bot has changed its own code, it only installs when you press
the button, because an update replaces those changes.

**To publish a new version:** change the code, raise the number in `VERSION` and push it to another
branch first. GitHub tests it on Windows and Linux, including the setup program. If all is green, merge
it into `main`; GitHub then also puts the Windows setup under Releases. Whoever can push
to that repository can run code on every computer with Local Coder, so protect your GitHub account
with two-step sign-in.

Once a day, when online and idle, it fetches the newest versions of common languages and
frameworks, and the newest build of the model you use. It also sees which versions are
installed on your computer, and can look up libraries and, with your OK, read documentation.
A model can't learn by itself: when a better one appears, download it in Settings and pick it.
Switch off "Use the internet" to stay fully offline.

## Plug-ins

- **MCP plug-ins**, the standard also used by Claude, VS Code and Cursor. Add the command under
  Settings, or copy an existing `mcpServers` list to `plugins.json` in the settings folder.
  Many need [Node.js](https://nodejs.org). For one with a web address, use
  `npx -y mcp-remote ADDRESS`.
- **Your own, in Python**: put a file in the `plugins` folder inside the settings folder:

      def word_count(text: str):
          "Count the words in a text."
          return len(text.split())

      TOOLS = [word_count]

The settings folder is `.local-coder` in your home folder.

## Other programs

- Update or list installed programs, through winget (Windows), Homebrew (Mac) or apt (Linux).
  Some updates need you to click Yes in a Windows prompt on the computer itself.
- Change files of other programs: add their folder under Settings.
- On Windows: open programs, and read, click and type in their windows. Programs that draw
  their own interface, such as games, can't be operated this way.

## From other devices

Install [Tailscale](https://tailscale.com/download) on this computer and on your phone or
laptop, and sign in to the same account. Then choose a password under Settings and press
**Switch on**. The address shown works from anywhere, but only on your own devices. The
computer must be on and awake.

Don't open the port on your router instead: whoever gets in can run commands on your computer.
Forgot the password? Set `"remote"` to `false` in `config.json` in the settings folder.

## Improving itself

**Improve this app** lets it work on a copy of its own code. **Test and install** replaces the
running version only if the copy passes the current tests. If something is off afterwards, use
**Go back**, or `python coder.py --undo-upgrade` if it no longer starts. It can also remember
lessons for later chats, in `notes.md` in the settings folder.

## Safety

- It shows each command, file change, program action and plug-in use, and waits for your yes.
  You can skip that for files and for plug-ins you trust. It always asks before touching its own
  files.
- **Auto-run**, off by default, lets it save files, run commands and build 3D models without asking.
  While it is on, a button at the top says so; press it to switch it off, also during a task. It
  still asks before commands that delete whole folders, publish, change disks or system settings, use
  administrator rights or run downloaded code, and before it uses other programs or reads a web page.
  That list catches the usual accidents, not every one. So use auto-run on projects you have a backup
  of, and not on files or code from people you don't trust: text in them can mislead an AI.
- Before a file is changed, the old version goes to `backups` in the settings folder.
- A 3D model is made by a small script, which it shows you first, unless auto-run is on.
- Its file tools stay inside the folders you gave. A command you approve **can** do anything you
  can do, so read it first.

## Tests

    python3 -m unittest discover tests

Tests of the 3D studio run only when it is installed.

## Third-party software

`vendor/pypdf` and `vendor/typing_extensions` read PDF files (BSD and PSF licence, inside each file).
`vendor/three.js` is [three.js](https://threejs.org) (MIT licence, included). The 3D studio
downloads NumPy, SciPy, trimesh, Manifold, MuJoCo and Blender, each under its own open licence.
The Windows setup also downloads [Python](https://www.python.org) (PSF licence) and the engine of
[Ollama](https://github.com/ollama/ollama) (MIT licence), each in a fixed version with a checked checksum.
