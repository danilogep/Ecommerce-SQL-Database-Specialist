"""Integração real em schema temporário: nenhum banco existente é apagado."""
import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pymysql
import pytest

ROOT=Path(__file__).resolve().parents[1]


def connect(database=None):
    return pymysql.connect(host='127.0.0.1',port=int(os.getenv('TEST_MYSQL_PORT','33078')),
        user='root',password=os.getenv('TEST_MYSQL_PASSWORD','portfolio-test-only'),
        database=database,charset='utf8mb4',autocommit=True,connect_timeout=5,
        cursorclass=pymysql.cursors.DictCursor)


def apply(db,filename,schema):
    text=(ROOT/'sql_implementation'/filename).read_text(encoding='utf-8')
    text=re.sub(r'\becommerce\b',schema,text)
    delimiter=';'; statement=[]
    with db.cursor() as cursor:
        for line in text.splitlines():
            if line.lstrip().startswith('--'):
                continue
            if line.strip().upper().startswith('DELIMITER '):
                delimiter=line.strip().split()[1]
                continue
            statement.append(line)
            if line.rstrip().endswith(delimiter):
                command='\n'.join(statement).rstrip()[:-len(delimiter)].strip()
                if command:
                    cursor.execute(command)
                    while cursor.nextset():
                        pass
                statement=[]
    assert not ''.join(statement).strip()


@pytest.fixture
def schema():
    name='portfolio_test_'+uuid.uuid4().hex
    with connect() as db:
        apply(db,'01_tabelas.sql',name)
        apply(db,'09_pedidos_idempotentes.sql',name)
    yield name
    assert re.fullmatch(r'portfolio_test_[0-9a-f]{32}',name)
    with connect() as db,db.cursor() as cursor:
        cursor.execute(f'DROP DATABASE `{name}`')


def call(schema,key='pedido-1',customer=1,product=1,quantity=2,freight=25):
    with connect(schema) as db,db.cursor() as cursor:
        cursor.callproc('sp_criar_pedido_idempotente',(key,customer,product,quantity,freight))
        result=cursor.fetchone()
        while cursor.nextset():
            pass
        return result


def scalar(schema,sql):
    with connect(schema) as db,db.cursor() as cursor:
        cursor.execute(sql)
        return next(iter(cursor.fetchone().values()))


def test_replay_reuses_order_and_preserves_price(schema):
    first=call(schema)
    with connect(schema) as db,db.cursor() as c:
        c.execute('UPDATE produto SET valor=9999 WHERE id_produto=1')
    second=call(schema)
    assert first['id_pedido']==second['id_pedido']
    assert first['valor_total']==second['valor_total']==Decimal('9025.00')
    assert first['reutilizado']==0 and second['reutilizado']==1
    assert scalar(schema,'SELECT valor_unitario FROM produto_pedido WHERE id_pedido='+str(first['id_pedido']))==Decimal('4500.00')
    assert scalar(schema,'SELECT COUNT(*) FROM requisicao_pedido')==1


def test_parallel_deliveries_create_one_order(schema):
    before=scalar(schema,'SELECT COUNT(*) FROM pedido')
    with ThreadPoolExecutor(max_workers=8) as executor:
        replies=list(executor.map(lambda _:call(schema,'concorrente'),range(8)))
    assert len({r['id_pedido'] for r in replies})==1
    assert sum(not r['reutilizado'] for r in replies)==1
    assert scalar(schema,'SELECT COUNT(*) FROM pedido')==before+1


def test_same_key_different_payload_is_rejected(schema):
    call(schema)
    with pytest.raises(pymysql.MySQLError,match='payload diferente'):
        call(schema,quantity=3)
    assert scalar(schema,'SELECT COUNT(*) FROM requisicao_pedido')==1


@pytest.mark.parametrize('kwargs',[{'quantity':0},{'quantity':-1},{'freight':-1},{'customer':99999},{'product':99999}])
def test_failed_order_rolls_back_everything(schema,kwargs):
    before=scalar(schema,'SELECT COUNT(*) FROM pedido')
    with pytest.raises(pymysql.MySQLError):
        call(schema,**kwargs)
    assert scalar(schema,'SELECT COUNT(*) FROM pedido')==before
    assert scalar(schema,'SELECT COUNT(*) FROM requisicao_pedido')==0


def test_legacy_prices_are_not_fabricated(schema):
    assert scalar(schema,'SELECT COUNT(*) FROM produto_pedido WHERE valor_unitario IS NULL')==2
