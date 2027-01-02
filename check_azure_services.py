import os
from dotenv import load_dotenv
from app.database.config import DatabaseProvider, DatabaseSettings
from app.database.connection import DatabaseConnectionFactory
from azure.storage.blob import BlobServiceClient
 
load_dotenv()
 
settings = DatabaseSettings.from_environment()
if settings.provider is not DatabaseProvider.SQLSERVER:
    raise RuntimeError("Azure service check requires DATABASE_PROVIDER=sqlserver.")

conn = DatabaseConnectionFactory(settings).connect()
try:
    count = conn.execute(
        "SELECT COUNT(*) FROM dbo.invoices"
    ).fetchone()[0]
    print(f"[OK] SQL invoices: {count}")
finally:
    conn.close()
 
connection_string = os.environ["AZURE_STORAGE_CONNECTION_STRING"]
container = os.getenv(
    "AZURE_STORAGE_CONTAINER",
    "acceptance-certificates"
)
 
service = BlobServiceClient.from_connection_string(
    connection_string
)
container_client = service.get_container_client(container)
 
print(f"[OK] Blob container: {container}")
for blob in container_client.list_blobs(results_per_page=10):
    print(f"  - {blob.name}")
