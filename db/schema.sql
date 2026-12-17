create table demo_stage (
  batch_id varchar2(32) not null, kind varchar2(1) not null,
  alert_id varchar2(100), txn_id varchar2(100), card_id varchar2(80),
  event_sec number(15), amount_yen number(18), txn_count number(10)
)
/
create table demo_alerts (
  alert_id varchar2(100) primary key, card_id varchar2(80) not null,
  total_yen number(18) not null, txn_count number(10) not null
)
/
create table demo_evidence (
  txn_id varchar2(100) primary key, alert_id varchar2(100) references demo_alerts not null,
  card_id varchar2(80) not null, event_sec number(15) not null, amount_yen number(18) not null
)
/
create table demo_receipt (
  singleton number primary key check(singleton=1), snapshot varchar2(24) not null,
  batch_id varchar2(32) not null, published_at timestamp with time zone not null
)
/
create or replace procedure demo_publish(p_batch varchar2, p_snapshot varchar2, p_alerts number, p_rows number) as
  n number;
begin
  lock table demo_receipt in exclusive mode;
  select count(*) into n from demo_stage where batch_id=p_batch and kind='P';
  if n <> 1 then raise_application_error(-20003,'JDBC probe mismatch'); end if;
  select count(*) into n from demo_stage where batch_id=p_batch and kind='A';
  if n <> p_alerts then raise_application_error(-20001,'alert count mismatch'); end if;
  select count(*) into n from demo_stage where batch_id=p_batch and kind='E';
  if n <> p_rows then raise_application_error(-20002,'evidence count mismatch'); end if;
  delete from demo_evidence;
  delete from demo_alerts;
  insert into demo_alerts select alert_id, card_id, amount_yen, txn_count from demo_stage
    where batch_id=p_batch and kind='A';
  insert into demo_evidence select txn_id, alert_id, card_id, event_sec, amount_yen from demo_stage
    where batch_id=p_batch and kind='E';
  select count(*) into n from demo_alerts a where
    a.txn_count <> (select count(*) from demo_evidence e where e.alert_id=a.alert_id) or
    a.total_yen <> (select sum(e.amount_yen) from demo_evidence e where e.alert_id=a.alert_id);
  if n > 0 then raise_application_error(-20003,'summary mismatch'); end if;
  delete from demo_receipt;
  insert into demo_receipt values(1,p_snapshot,p_batch,systimestamp);
  delete from demo_stage where batch_id=p_batch;
end;
/
