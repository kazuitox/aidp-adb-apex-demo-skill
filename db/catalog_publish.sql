create or replace procedure @OWNER@.demo_publish(
    p_batch varchar2, p_snapshot varchar2, p_count number, p_total number
) authid definer as
    n number;
    total number;
begin
    -- 受領履歴と公開先を直列化し、応答断後も同じバッチを再公開しない。
    lock table demo_batches in exclusive mode wait 30;
    lock table demo_stage in share mode wait 30;
    select count(*) into n from demo_batches where batch_id=p_batch;
    if n > 0 then
        select count(*) into n from demo_batches b join demo_receipt r on r.batch_id=b.batch_id
          where b.batch_id=p_batch and b.snapshot=p_snapshot and b.row_count=p_count and b.total_value=p_total;
        if n != 1 then raise_application_error(-20101,'batch conflict or superseded'); end if;
        return;
    end if;
    select count(*), nvl(sum(metric_value),0) into n,total from demo_stage where batch_id=p_batch and kind='E';
    if n != p_count or total != p_total then raise_application_error(-20102,'detail mismatch'); end if;
    select count(*) into n from demo_stage where batch_id=p_batch and kind='A';
    if n != p_count then raise_application_error(-20103,'summary mismatch'); end if;
    select count(*) into n from demo_stage where batch_id=p_batch and kind='P'
        and detail_id=p_snapshot and detail_count=p_count and metric_value=p_total;
    if n != 1 then raise_application_error(-20104,'manifest mismatch'); end if;
    select count(*) into n from demo_stage where batch_id=p_batch;
    if n != p_count*2+1 then raise_application_error(-20105,'unexpected rows'); end if;
    delete from demo_evidence;
    delete from demo_alerts;
    insert into demo_alerts select alert_id,entity_name,metric_value,detail_count
        from demo_stage where batch_id=p_batch and kind='A';
    insert into demo_evidence select detail_id,alert_id,entity_name,reason,metric_value
        from demo_stage where batch_id=p_batch and kind='E';
    select count(*) into n from demo_alerts a where a.detail_count != 1 or
        not exists (select 1 from demo_evidence e where e.alert_id=a.alert_id
          and e.metric_value=a.total_value and e.entity_name=a.entity_name);
    if n != 0 then raise_application_error(-20106,'invalid aggregate'); end if;
    insert into demo_batches values(p_batch,p_snapshot,p_count,p_total,systimestamp);
    merge into demo_receipt r using (select 1 id from dual) s on (r.singleton=s.id)
    when matched then update set snapshot=p_snapshot,batch_id=p_batch,published_at=systimestamp
    when not matched then insert values(1,p_snapshot,p_batch,systimestamp);
end;
