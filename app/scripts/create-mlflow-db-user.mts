// Creates (or resets) MLflow's least-privilege MySQL account: astra_mlflow,
// and the mlflow_db database it owns, on the same RDS instance the app uses.
//
// Unlike astra_app (create-app-user.mts), there is no clone account: MLflow
// tracking is not a zero-downtime-critical path, so a password change can
// tolerate MLflow's pod reconnecting rather than needing the rotation
// scheme's alternating accounts.
//
// Run by scripts/create-mlflow-db-user.sh, which supplies the master login
// and a freshly generated password through the environment. Safe to run
// again: it resets the password and re-applies exactly the same rights.
//
//   ADMIN_DATABASE_URL  master login, from the RDS-managed secret
//   MLFLOW_PASSWORD     password for astra_mlflow
import { createConnection } from "mariadb";

const USER = "astra_mlflow";
// Connections from inside the VPC only (172.20.0.0/16). MLflow's pod reaches
// RDS from there; nothing outside the VPC can use this login even with the
// password. APP_HOST exists only so the script can be tested against a local
// database.
const HOST = process.env.APP_HOST ?? "172.20.%";
if (!/^[0-9A-Za-z.%_-]+$/.test(HOST)) throw new Error("APP_HOST contains unexpected characters");
const DATABASE = "mlflow_db";

async function main() {
  const adminUrl = process.env.ADMIN_DATABASE_URL;
  const password = process.env.MLFLOW_PASSWORD;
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
    // Not u.pathname: the admin URL points at astradb, but mlflow_db does
    // not exist yet on a first run, so connect with no default database.
    allowPublicKeyRetrieval: true,
  });
  try {
    await conn.query(`CREATE DATABASE IF NOT EXISTS \`${DATABASE}\``);

    await conn.query(`CREATE USER IF NOT EXISTS '${USER}'@'${HOST}' IDENTIFIED BY ?`, [password]);
    // Also covers a re-run: the user exists, so reset its password.
    await conn.query(`ALTER USER '${USER}'@'${HOST}' IDENTIFIED BY ?`, [password]);

    // Start from nothing so a re-run can never leave extra rights behind.
    await conn.query(`REVOKE ALL PRIVILEGES, GRANT OPTION FROM '${USER}'@'${HOST}'`);
    // MLflow's own schema migrations (mlflow db upgrade) need to create and
    // alter tables in mlflow_db, unlike the app's read/write-only astra_app -
    // but scoped to mlflow_db only, never astradb or any other database.
    await conn.query(
      `GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES, DROP ON \`${DATABASE}\`.* TO '${USER}'@'${HOST}'`,
    );

    const grants = await conn.query(`SHOW GRANTS FOR '${USER}'@'${HOST}'`);
    for (const row of grants as Record<string, string>[]) console.log(Object.values(row)[0]);
  } finally {
    await conn.end();
  }
}

main().catch((error) => {
  // Never print the connection URL or password.
  console.error("create-mlflow-db-user failed:", error instanceof Error ? error.message : String(error));
  process.exit(1);
});
