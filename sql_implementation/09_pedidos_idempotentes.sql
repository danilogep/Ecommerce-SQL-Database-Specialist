-- Migração incremental, aplicada uma vez depois de 01_tabelas.sql.
-- Não recria o banco nem recalcula preços históricos de itens antigos.
SET NAMES utf8mb4;
USE ecommerce;

ALTER TABLE produto_pedido ADD COLUMN valor_unitario DECIMAL(10,2) NULL
    COMMENT 'Preço congelado na criação; NULL nos itens legados sem histórico confiável';

CREATE TABLE requisicao_pedido (
    chave VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    payload_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    id_pedido INT NULL UNIQUE,
    criado_em TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_requisicao_pedido FOREIGN KEY (id_pedido) REFERENCES pedido(id_pedido)
);

DELIMITER $$
CREATE PROCEDURE sp_criar_pedido_idempotente(
    IN p_chave VARCHAR(64), IN p_cliente INT, IN p_produto INT,
    IN p_quantidade INT, IN p_frete DECIMAL(10,2)
)
BEGIN
    DECLARE v_hash CHAR(64);
    DECLARE v_hash_existente CHAR(64);
    DECLARE v_pedido INT;
    DECLARE v_preco DECIMAL(10,2) DEFAULT NULL;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_chave IS NULL OR p_chave NOT REGEXP '^[A-Za-z0-9._:-]+$'
       OR p_cliente IS NULL OR p_cliente <= 0 OR p_produto IS NULL OR p_produto <= 0
       OR p_quantidade IS NULL OR p_quantidade < 1 OR p_quantidade > 1000000
       OR p_frete IS NULL OR p_frete < 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Parametros de pedido invalidos';
    END IF;

    SET v_hash=SHA2(CONCAT(p_cliente,'|',p_produto,'|',p_quantidade,'|',p_frete),256);
    START TRANSACTION;
    -- O UPSERT adquire o lock da chave; uma chamada concorrente espera o commit.
    INSERT INTO requisicao_pedido(chave,payload_hash) VALUES(p_chave,v_hash)
    ON DUPLICATE KEY UPDATE chave=requisicao_pedido.chave;
    SELECT payload_hash,id_pedido INTO v_hash_existente,v_pedido
      FROM requisicao_pedido WHERE chave=p_chave FOR UPDATE;
    IF v_hash_existente <> v_hash THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Chave reutilizada com payload diferente';
    END IF;
    IF v_pedido IS NULL THEN
        SELECT valor INTO v_preco FROM produto WHERE id_produto=p_produto FOR SHARE;
        IF v_preco IS NULL OR v_preco < 0 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Produto inexistente ou preco invalido';
        END IF;
        INSERT INTO pedido(id_cliente,status_pedido,descricao,frete,valor_total)
            VALUES(p_cliente,'Processando','Pedido idempotente',p_frete,v_preco*p_quantidade+p_frete);
        SET v_pedido=LAST_INSERT_ID();
        INSERT INTO produto_pedido(id_pedido,id_produto,quantidade,status,valor_unitario)
            VALUES(v_pedido,p_produto,p_quantidade,'Disponível',v_preco);
        UPDATE requisicao_pedido SET id_pedido=v_pedido WHERE chave=p_chave;
        COMMIT;
        SELECT id_pedido,valor_total,FALSE AS reutilizado FROM pedido WHERE id_pedido=v_pedido;
    ELSE
        COMMIT;
        SELECT id_pedido,valor_total,TRUE AS reutilizado FROM pedido WHERE id_pedido=v_pedido;
    END IF;
END $$
DELIMITER ;
