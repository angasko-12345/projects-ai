# history-yt — discovery shim

The product instructions are `histyt/AGENTS.md`, one level down, because that is where the
package lives. Instruction discovery walks from the repository root toward the working
directory and does not descend, so an agent launched here would otherwise get no product
rules at all.

Read `histyt/AGENTS.md` before working in this product. Canonical memory starts at
`.agents/memory/global.md`, then `workspace.md`, `project.md`; this product's detail is
`.agents/memory/history-yt.md`. The monorepo contract is the root `AGENTS.md` and
`.agents/AGENTS.md`.
