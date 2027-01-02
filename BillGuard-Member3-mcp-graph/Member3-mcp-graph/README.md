# Member 3 (Gayatri): MCP server and Microsoft Graph email

Hi Gayatri, this is **your part** of the BillGuard AI project: **MCP server and Microsoft Graph email**.
You own **29 files** (listed in `FILES.txt`), under: backend, docs, mcp, tests.
Inside `repo\` the folders mirror the real repository paths. Copy the contents of `repo\` over your clone, and nothing else.
Each file belongs to exactly one member, so pull requests do not conflict.

## 1. Get the repo
```powershell
cd C:\Users\<you>
git clone https://github.com/nihal-parkar/Pre-bill-Validation-Agent.git   # skip if already cloned
cd Pre-bill-Validation-Agent
git pull
git checkout -b feature/member3-gayatri-mcp-graph
```

## 2. Copy your files in
Unzip this ZIP (for example to `$HOME\mine`), then:
```powershell
Copy-Item "$HOME\mine\Member3-mcp-graph\repo\*" . -Recurse -Force
git status --short
```
Read the list. You should see only files from `FILES.txt`, and never `.env`, `.venv`, `node_modules` or any `.db` file.
(LF/CRLF warnings are harmless.)

## 3. Commit and push
```powershell
git add .
git commit -m "Member 3 (Gayatri): MCP server and Microsoft Graph email"
git push -u origin feature/member3-gayatri-mcp-graph
```

## 4. Open the pull request on GitHub
- Click **Compare & pull request**. Base branch: `main`.
- Title: `Member 3 (Gayatri): MCP server and Microsoft Graph email`
- Description: what you added, which folders, and "Tests: see FILES.txt; full tests run after all parts are merged".
- Ask the reviewer named in the group message to review. Do not merge your own pull request.

## Important
- Merge order: Nihal (4), Anushka (1), Shriya (2), Gayatri (3), then Mrudula (5). CI can be red until all five are merged. That is expected.
- Never edit a file that is not in your list. If you need a change in someone else's file, ask that member.
- Never commit secrets. Only `.env.example` belongs in git.
- After everything is merged, run `python -m pytest -q` from the repo root.
