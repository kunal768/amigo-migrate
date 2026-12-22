// Creates Amigo's MongoDB login. Runs once, on the first start of the compose `mongo` service, as the
// root user from MONGO_INITDB_ROOT_USERNAME (docker-entrypoint-initdb.d).
//   amigo_reader: the read role on the demo databases and nothing else, so the server itself refuses
//                 any write. Amigo's connection test checks this (connectionStatus with showPrivileges).
// Seed scripts write with the root user (MONGODB_ADMIN_URI), never with amigo_reader.
const databases = ["shop", "pagila"];
db.getSiblingDB("admin").createUser({
  user: "amigo_reader",
  pwd: process.env.AMIGO_READER_PASSWORD || "amigo_reader",
  roles: databases.map((name) => ({ role: "read", db: name })),
});
