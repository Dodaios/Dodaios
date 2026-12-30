# Debug sessions (Agentic IDE)

The Agentic IDE can run a program under a debugger and give the paused
program's state to a coding agent. The agent then sees the call stack, the
variables and the breakpoints instead of a description of the bug.

## Using it

| Action | How |
| --- | --- |
| Set a breakpoint | Click left of a line number in the code editor (Python and Node.js files). A red dot marks it; a second click removes it. A breakpoint moves with its code when lines are added above it |
| Start a program | Open the side panel's **Debug** tab (letter **D** in the "Open a surface" launcher) and press **Debug _file_**. It starts the file the editor shows. The gear opens three fields: another program (a file of the workspace, or `-m module` for a Python module), arguments, and the interpreter |
| Where it stops | On a breakpoint, and on an error that nothing catches. The editor opens the line and highlights it |
| Steer it | **Continue**, **Step over**, **Step into**, **Step out**, **Pause**, **Stop** |
| Read its state | **Call stack** (a click opens the line and shows that call's variables), **Variables** (an arrow opens an object, a list or a dictionary), the expression field (evaluates in the selected call), **Output** |
| Give it to an agent | **Attach to chat** in the Debug tab, or the bug button in a thread's message box (shown while a program is paused). Choose the whole session, all variables of one scope, one variable, or the value of an expression. The choice appears as a pill above the message and is sent with it; a click on the pill shows its text |

Up to four programs can be under the debugger at the same time.

## What the agent receives

A text block inside the message, so it works the same for every coding-agent
runner (command-line and ACP). It starts with `[Debug Session]` and holds:

- the program, its runtime, and why it is paused (with the error's type and message),
- the call stack, innermost call first,
- for the first four calls: the lines around the paused line and the variables,
- the innermost call's objects opened one level,
- the breakpoints and the last lines of the program's output.

It is a snapshot from the moment of attaching. Functions, classes and modules
are counted, not listed. The block is cut at 14,000 characters.

**A value whose name looks like a credential is not sent.** A variable named
like `api_key`, `token`, `password`, `secret`, `credential`, `cookie` or
`authorization` appears as `<hidden: the name looks like a credential>`. A
dictionary or an object whose own text mentions such a name appears as
`<hidden: a name inside looks like a credential>`, and its parts are listed
one by one with the same rule. The Debug tab itself shows the person their own
values.

The check goes by names. A secret under an ordinary name (`config.value`), in
a plain text value or in the program's output is sent as it is. A click on the
pill shows the exact text the agent will receive: read it before sending when
the program handles secrets.

## Runtimes

| Runtime | How it is debugged | What it needs |
| --- | --- | --- |
| Python 3.8 or newer | A tracer built on the standard library (`debuggee/pytracer.py`) runs inside the program, started with the program's own interpreter | Nothing installed in the project. The interpreter is the workspace's `.venv`, `venv` or `env`, else `python3` / `python` (on Windows also `py`) from the `PATH`, else the one named under **Interpreter** |
| Node.js | Node's own inspector (`node --inspect-brk` on a free loopback port) | `node` on the `PATH`, or named under **Interpreter**. `.ts` files run where the installed Node runs them directly |

The program runs in the workspace folder with the app's environment, like a
command typed into one of the workspace's terminals. Its standard input is closed.

When an agent starts it, the program is told so, like the agent's shell lines: what
it calls in the app counts as the agent's. An argument, an expression or a condition
an agent sends is judged as code in a shell line is
([risky-actions.md](risky-actions.md)). Outside Bypass it also asks first when it
calls something in a program that you started, because it would run there as yours.
Looking at a value is free.

## Limits

- Python: a breakpoint pauses the thread that reaches it; the other threads
  keep running. An uncaught error pauses the main thread only. Child processes
  are not traced.
- Python: while no breakpoint is set, **Pause** takes effect at the next line
  the program runs in its own code, not inside a long call into C code.
- Node.js: breakpoints are placed by file and line of the file that runs. Code
  that a bundler or a transpiler rewrote first (source maps) is not mapped back.
- Node.js: a child process the program forks runs without the debugger.
- A breakpoint keeps its line when the whole file is reloaded from disk (an
  agent's edit); it does not follow the code in that case.
- A program that reads from the keyboard cannot be debugged here; use a terminal.
- Sessions are kept in memory. A program under the debugger ends when the app quits.
- Breakpoints are kept per workspace in the window's local storage.

## Platforms

The same code runs on Windows, macOS and Linux, and on a server without a
screen: the debugger needs no window of its own. Verified on Windows with
Python 3.11, 3.12 and 3.14 and Node.js 24. The automated tests start a real
Python program on every platform CI runs, and a Node.js program where Node is
installed. Not yet checked by hand on a Mac or a Linux desktop.

## Where it lives

- Backend: `dodaios/agentic_ide/debugging/`: `manager.py` (sessions),
  `python_session.py` and `debuggee/pytracer.py`, `node_session.py`,
  `prompt.py` (the text for the agent). Routes under
  `/api/agentic-ide/debug` in `dodaios/ui/web/agentic_ide_debug_routes.py`.
- Frontend: `components/agentic/sidePanel/debug/` (the tab, the attach menu,
  the staged attachments), `components/agentic/threads/ComposerDebugStrip.tsx`
  (the pills and the bug button), `components/agentic/editor/debugGutter.ts`
  (breakpoints in the editor), `store/debugSessions.ts`, `lib/debugApi.ts`.
- Tests: `tests/unit/agentic_ide/test_debug_sessions.py` (real programs),
  `test_debug_prompt.py`, `test_debug_routes.py`, and the `*.test.ts(x)` files
  beside the frontend modules.
