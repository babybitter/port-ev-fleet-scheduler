// Refuse to install when the active Node is not the version pinned in .nvmrc.
//
// pnpm only warns about the `engines` field of the project itself, so this check
// turns the pin into a hard stop with instructions on how to switch.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const pinned = readFileSync(fileURLToPath(new URL("../../.nvmrc", import.meta.url)), "utf8").trim();
const active = process.versions.node;

if (active !== pinned) {
  console.error(
    `Node ${pinned} is required (see .nvmrc), but this shell is running Node ${active}.`,
    "Run `bash infra/scripts/bootstrap.sh`, or activate the pinned version with fnm or nvm.",
  );
  process.exit(1);
}
