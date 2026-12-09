# Start and queue GitHub issues

Start Qoqpit using the [run instructions](../README.md#run-it). Install the
GitHub CLI (`gh`) where the kernel runs and sign in with the GitHub account
assigned to the issues. That account needs read access to each repository.
On the place where your agents will run, have a Git checkout with at least
one commit and a working agent harness. The local place also needs tmux.

## Set up Tasks

Open **Settings** → **Tasks** and add a row to **GitHub repositories** for
each repository with **Add a repository**. Enter its name as `owner/repo`,
and in **Folder** the path of its checkout, which fills in the repository
folder when you start a task; leave it empty to enter one each time. Use a
path on the place you will select. **Add repository** saves the row; each
row has **Edit** and **Remove**.

For your first task, keep **Default agent kind** and **Default place** as
they are and leave **Agent for tasks without a kind** on **First enabled**, which names
that harness. Pick an agent kind and a place by name in the start dialog.
Each of the three settings is a list of the agent kinds, places and enabled
harnesses by name; choose another to change what the start dialog offers
first or which harness a task uses when its agent kind names none.

**Working tasks** sets the number of tasks that can run at once. It
defaults to 3. Set it to 1 to try the queue below.

## Start a task

1. Open **Tasks** in the sidebar. It lists open GitHub issues assigned to
   your signed-in account in the configured repositories. Use **Refresh**
   to read GitHub again. If a repository shows an error, check the sign-in
   and access of the `gh` command used by the kernel.
2. Select **Start** next to a **Not started** issue. In **Start task**,
   choose the **Agent kind** and **Place**. Check **Repository folder** or
   enter the checkout path on that place. Select **Start** in the dialog.
3. When the task is **Working**, select **Open chat** on its row. The chat
   contains the issue title, description and link as its first message.
   The session header shows a branch such as `task-42-fix-the-export`.
   The agent works in its own Git worktree, based on the commit checked
   out in your repository.

## Use the queue

With **Working tasks** set to 1, start a second issue while the first is
**Working**. The second shows **Waiting**. Select **Remove** while it is
queued to take it out. If the issue is still open and assigned to you,
it returns to **Not started**. Start it again so there is a task waiting.

In the session list, hover over the first task's session and use its end
control. Confirm with **End session**. The first task becomes **Finished**,
and the next waiting task starts automatically. Qoqpit takes tasks in the
order you submitted them. A task also becomes **Finished** when Qoqpit
sees its GitHub issue closed.
Use **Open chat** on a task with a linked session to return to its chat.
Tasks reads GitHub issues. To change their assignment or status, use
GitHub.
