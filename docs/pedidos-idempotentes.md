# Pedidos idempotentes e preço histórico

Evolução de 8 de dezembro de 2026. O objetivo é receber uma criação de pedido repetida sem duplicar o pedido, e manter o preço vendido mesmo depois de uma alteração no catálogo.

**Validação executada:** nove testes de integração aprovados no MySQL 8.4.11 local, incluindo oito chamadas concorrentes, repetição, conflito de payload e rollback.

## Contrato implementado

```sql
CALL sp_criar_pedido_idempotente('checkout-demo-001', 1, 1, 2, 25.00);
```

Parâmetros: chave da operação, cliente, produto, quantidade e frete. A rotina retorna `id_pedido`, `valor_total` e `reutilizado`.

- A primeira chamada cria o pedido, seu item com preço unitário congelado e a chave de idempotência na mesma transação.
- A mesma chave com os mesmos parâmetros retorna o pedido existente, inclusive se o preço atual do produto mudou.
- A mesma chave com parâmetros diferentes gera erro, em vez de reaproveitar silenciosamente outro pedido.
- O `UPSERT` da chave serializa entregas concorrentes. Oito chamadas concorrentes devem produzir uma única criação.
- Quantidade não positiva, frete negativo, produto ou cliente inexistente não deixam pedido nem chave órfã. O handler faz rollback e propaga o erro com `RESIGNAL`.
- Itens antigos mantêm `valor_unitario=NULL`: não se inventa o preço histórico a partir do catálogo atual.

O pedido de teste com duas unidades a R$ 4.500 e frete de R$ 25 totaliza R$ 9.025. Depois de alterar o catálogo para R$ 9.999, repetir a operação deve manter R$ 9.025 e o preço unitário original de R$ 4.500. Esses valores vêm das fixtures, não são transações comerciais reais.

## Instalação e migração

`09_pedidos_idempotentes.sql` é uma migração de aplicação única sobre o schema do projeto. Em um banco existente de demonstração, aplique-a uma vez; não rode `01_tabelas.sql`, que é destrutivo. A inicialização do Docker Compose foi atualizada para incluir 09 em volumes novos; volumes já inicializados exigem a migração manual.

## Reproduzir a validação

```powershell
docker run --detach --rm --name portfolio-ecommerce-test --publish 127.0.0.1:33078:3306 --env MYSQL_ROOT_PASSWORD=portfolio-test-only mysql:8.4
# Espere o servidor ficar disponível antes dos testes.
python -m pip install -r requirements-dev.txt
python -m pytest tests/test_orders.py -q
docker stop portfolio-ecommerce-test
```

As credenciais acima são fictícias, apenas para o container local descartável. A suíte cria schemas com prefixo `portfolio_test_` e identificador aleatório, adapta a inicialização para esse nome e remove somente o schema de cada teste. Ela não apaga o banco ecommerce existente nem utiliza o MySQL instalado do usuário. `TEST_MYSQL_PORT` e `TEST_MYSQL_PASSWORD` configuram o servidor de teste; nunca aponte a suíte para produção.

## Limites e decisões

A procedure controla sua própria transação: use uma conexão dedicada e não a invoque dentro de outra transação da aplicação. Esta versão cria um pedido de um produto, não processa pagamento, reserva de estoque, frete externo ou múltiplos itens. Idempotência de pedido não equivale a entrega “exactly once” de todos os efeitos externos. A retenção das chaves precisa cobrir a janela de reentrega; excluir uma chave permite recriar um pedido. Deadlocks e indisponibilidade ainda exigem tentativas com a mesma chave e política de backoff na aplicação cliente. Não há alegação de operação em produção.
