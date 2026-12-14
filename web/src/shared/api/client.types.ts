// What the type checker is to insist on for the client. Nothing here runs: no
// test imports this file, and `tsc` goes over it with the rest.

import { api, openSession, readCommand, sendCommand } from "./client";
import type { Command } from "./generated/command.v1";
import type { Session } from "./generated/session.v1";

const ASKED = { command_id: "CMD-0042", expected_revision: 1841, action: "run.pause" };

// What comes back is what the contract says, without a cast.
const session: Promise<Session> = openSession({ admin_code: "correct-horse-battery-staple" });
const receipt: Promise<Command> = readCommand("CMD-0042");
const sent: Promise<Command> = sendCommand("RUN-7F3A", ASKED);

// @ts-expect-error no route leads there
api.GET("/api/v1/no-such-route");

// @ts-expect-error a command names the revision of the run it was written against
sendCommand("RUN-7F3A", { command_id: "CMD-0042", action: "run.pause" });

// @ts-expect-error the parameter of the path is asked for by its name
api.POST("/api/v1/runs/{run_id}/commands", { body: ASKED });

// @ts-expect-error the administrator code is text, or nothing
openSession({ admin_code: 42 });

// @ts-expect-error a receipt is queued, acknowledged, rejected or failed, and nothing else
readCommand("CMD-0042").then((command) => command.status === "delivered");

export { session, sent, receipt };
