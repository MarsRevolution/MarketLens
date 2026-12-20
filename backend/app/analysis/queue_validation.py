"""Queue the nine-anchor exploratory batch after active KiT runs finish."""
import time
from contextlib import closing
from . import history_store, replay, validate_archive, export_validation, store
from app.providers import market_bars

def main():
    key=validate_archive.prepare(nine=True)[0]
    current=replay.status(key)
    if current["status"]=="completed":
        print("Already complete",key,flush=True);return
    replay.set_status(key,"queued")
    print("Waiting for current KiT job(s) before starting",key,flush=True)
    while replay.status(key)["status"]=="queued":
        with closing(history_store.db()) as conn:
            busy=conn.execute("SELECT COUNT(*) FROM batches WHERE id!=? AND status='running'",(key,)).fetchone()[0]
            conn.execute("UPDATE batches SET updated_at=? WHERE id=? AND status='queued'",(store.utc(market_bars.clock()),key))
            conn.commit()
        if not busy:
            replay.run(key)
            break
        time.sleep(15)
    export_validation.export()
    print(replay.status(key),flush=True)
if __name__=="__main__": main()
