// Creates (or resets) the ML Training CronJob's read-only MySQL account:
// astra_ml_reader. SELECT only, and only on the two tables the trainer
// reads (oee_summaries, machine_events) - it never needs the rest of
// astradb, and never writes anything.
//
// Run by scripts/create-ml-reader-user.sh, which supplies the master login
// and a freshly generated password through the environment. Safe to run
// again: it resets the password and re-applies exactly the same rights.
//
//   ADMIN_DATABASE_URL  master login, from the RDS-managed secret
//   ML_READER_PASSWORD  password for astra_ml_reader
import { createConnection } from "mariadb";

const USER = "astra_ml_reader";
// Connections from inside the VPC only (172.20.0.0/16). The Training
// CronJob's pod reaches RDS from there; nothing outside the VPC can use this
// login even with the password. APP_HOST exists only so the script can be
// tested against a local database.
const HOST = process.env.APP_HOST ?? "172.20.%";
if (!/^[0-9A-Za-z.%_-]+$/.test(HOST)) throw new Error("APP_HOST contains unexpected characters");
const DATABASE = "astradb";

async function main() {
  const adminUrl = process.env.ADMIN_DATABASE_URL;
  const password = process.env.ML_READER_PASSWORD;
  if (!adminUrl) throw new Error("ADMIN_DATABASE_URL is required");
  if (!password || password.length < 24) throw new Error(`A password of at least 24 characters is required for ${USER}`);

  // Discrete options, not the URL: the driver echoes a URL (password
  // included) in its parse errors, and this login is the master password.
  const u = new URL(adminUrl);
  const conn = await createConnection({
    host: u.hostname,
    port: Number(u.port || 3306),
    user: decodeURIComponent(u.username),
    password: decodeURIComponent(u.password),
    database: u.pathname.slice(1),
    allowPublicKeyRetrieval: true,
  });
  try {
    await conn.query(`CREATE USER IF NOT EXISTS '${USER}'@'${HOST}' IDENTIFIED BY ?`, [password]);
    // Also covers a re-run: the user exists, so reset its password.
    await conn.query(`ALTER USER '${USER}'@'${HOST}' IDENTIFIED BY ?`, [password]);

    // Start from nothing so a re-run can never leave extra rights behind.
    await conn.query(`REVOKE ALL PRIVILEGES, GRANT OPTION FROM '${USER}'@'${HOST}'`);
    // Read-only, and only the two tables training actually reads. No access
    // to operators, alarms, shift handovers or any other table in astradb.
    await conn.query(`GRANT SELECT ON \`${DATABASE}\`.\`oee_summaries\` TO '${USER}'@'${HOST}'`);
    await conn.query(`GRANT SELECT ON \`${DATABASE}\`.\`machine_events\` TO '${USER}'@'${HOST}'`);

    const grants = await conn.query(`SHOW GRANTS FOR '${USER}'@'${HOST}'`);
    for (const row of grants as Record<string, string>[]) console.log(Object.values(row)[0]);
  } finally {
    await conn.end();
  }
}

main().catch((error) => {
  // Never print the connection URL or password.
  console.error("create-ml-reader-user failed:", error instanceof Error ? error.message : String(error));
  process.exit(1);
});
