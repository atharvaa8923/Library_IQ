"""Safe CRUD demonstration using isolated demo records; cleans up afterwards."""
import uuid
from sqlalchemy import text
import config

def main():
    code='D'+uuid.uuid4().hex[:8]
    with config.mysql_engine().connect() as c:
        tx=c.begin()
        try:
            c.execute(text('INSERT INTO publishers(name) VALUES (:n)'),{'n':code})
            print(c.execute(text('SELECT publisher_id,name FROM publishers WHERE name=:n'),{'n':code}).all())
            c.execute(text('UPDATE publishers SET name=:new WHERE name=:old'),{'new':code+'X','old':code})
            print(c.execute(text('SELECT name FROM publishers WHERE name=:n'),{'n':code+'X'}).all())
        finally: tx.rollback()
    col=config.mongo_db().feedback
    oid=col.insert_one({'feedback_id':code,'topic':'demo','member':{'card_number':'DEMO'},'tags':['demo']}).inserted_id
    try:
        print(col.find_one({'_id':oid})); print(col.update_one({'_id':oid},{'$set':{'topic':'demo_updated'}}).modified_count)
    finally: print('Deleted:',col.delete_one({'_id':oid}).deleted_count)
if __name__=='__main__': main()
