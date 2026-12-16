"""Explicit local operator enrollment. No live legacy DB, server, or model is started."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from .identity import IdentityService
from .key_vault import load_or_create_key
from .local_store import LocalStore
from .practice_recovery import MAX_EXPORT,MAX_RETAIN,RETENTION_REASONS,legacy_recovery_for,open_frozen_snapshot,sign_device_approval
from .store import StoreError,_safe_path


def nested_path(root,name):
    path=Path(name)
    if not path.is_absolute():path=root/path
    return _safe_path(root,path)[1]


def read_object(path,max_bytes,*,include_raw=False):
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError('duplicate_input_key')
            result[k]=v
        return result
    def invalid_constant(_):raise ValueError('non_finite_number')
    with path.open('rb') as source:raw=source.read(max_bytes+1)
    if len(raw)>max_bytes:raise ValueError('legacy_file_too_large')
    value=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=pairs,parse_constant=invalid_constant)
    if not isinstance(value,dict):raise ValueError('invalid_input_object')
    return (value,raw) if include_raw else value


def local_recovery(root):
    key=load_or_create_key(root,create=False)
    store=LocalStore.open(root,db_path=root/'ict.sqlite3',key_id=hashlib.sha256(key).hexdigest())
    return legacy_recovery_for(store,IdentityService(store,server_key=key))


def write_new(target,value):
    with os.fdopen(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf-8') as output:
        json.dump(value,output,ensure_ascii=False,separators=(',',':'));output.write('\n')


def approve(root,snapshot_name,approval_file,export_file,output_file,selection_file=None,selected_export_file=None):
    root=Path(root).absolute()
    # Do not initialize, upgrade, or scan real workspaces. An operator supplies
    # exact paths and has already verified the original device and student.
    target=nested_path(root,output_file)
    if target.suffix!='.json' or target.exists() or not target.parent.is_dir():raise ValueError('private_grant_file_must_be_new')
    proof=read_object(nested_path(root,approval_file),4096)
    original=raw=selection=selected=None
    if selection_file is not None:
        selected=nested_path(root,selected_export_file)
        if selected==target or selected.suffix!='.json' or selected.exists() or not selected.parent.is_dir():raise ValueError('selected_export_must_be_new')
        source_file=nested_path(root,export_file)
        if source_file.parent.resolve()!= (root/'retained-legacy-exports').resolve():raise ValueError('source_export_not_in_verified_retention')
        original,raw=read_object(source_file,MAX_RETAIN,include_raw=True)
        selection=read_object(nested_path(root,selection_file),16384)
    else:exported=read_object(nested_path(root,export_file),MAX_EXPORT)
    recovery=local_recovery(root)
    proof=sign_device_approval(recovery._operator_key,proof)
    source=open_frozen_snapshot(root/'verified-legacy-snapshots',snapshot_name,source_id=proof['source_id'],expected_sha256=proof['source_sha256'])
    try:
        if selection is not None:result,exported=recovery.approve_selection(source,original,hashlib.sha256(raw).hexdigest(),selection,proof)
        else:result=recovery.approve(source,exported,proof)
    finally:source.close()
    if selected is not None:write_new(selected,exported)
    write_new(target,result)
    return result['entry_count']


def retain(root,export_file,reason):
    root=Path(root).absolute();folder=root/'retained-legacy-exports'
    if Path(export_file).name!=export_file or not export_file.endswith('.json'):raise ValueError('retained_export_basename_required')
    path=nested_path(folder,export_file)
    export,raw=read_object(path,MAX_RETAIN,include_raw=True)
    return local_recovery(root).record_retention(export,file_name=path.name,file_sha256=hashlib.sha256(raw).hexdigest(),file_size=len(raw),reason=reason)


def main(argv=None):
    parser=argparse.ArgumentParser(description='循知本机操作员工具：仅核验已归档的旧设备队列副本。')
    sub=parser.add_subparsers(dest='command',required=True)
    command=sub.add_parser('approve',help='给已经独立核验设备与归属的学生签发一次性恢复码')
    for name in ('workspace','approval','export','snapshot','output'):command.add_argument('--'+name,required=True)
    command.add_argument('--confirm-verified-device',action='store_true',required=True,
        help='已通过本机操作员流程核验设备、授权学生和备份来源；知道旧 learner ID 不是核验。')
    command.add_argument('--selection',help='从已保留原件选取的三条队列的从零开始顺序索引')
    command.add_argument('--selected-export',help='另行写到新文件的待恢复批次，不改写保留原件')
    keep=sub.add_parser('retain',help='登记原文件的保留与待处理状态，不授权、不标记已同步')
    for name in ('workspace','export'):keep.add_argument('--'+name,required=True)
    keep.add_argument('--reason',choices=RETENTION_REASONS,required=True)
    keep.add_argument('--confirm-retention',action='store_true',required=True,help='已确认原文件放在本机私密归档目录，并保留所有待处理项。')
    args=parser.parse_args(argv)
    if args.command=='approve' and bool(args.selection)!=bool(args.selected_export):parser.error('--selection and --selected-export must be supplied together')
    try:
        if args.command=='retain':
            retained=retain(args.workspace,args.export,args.reason)
            print('已登记待处理原文件：'+retained.id+'；未签发恢复码或确认同步。');return
        count=approve(args.workspace,args.snapshot,args.approval,args.export,args.output,args.selection,args.selected_export)
    except (ValueError,KeyError,OSError,StoreError,RecursionError):
        parser.exit(2,'签发失败：请核验本机授权、快照摘要、原文件和输出路径；没有打开旧库或启动旧服务。\n')
    print(f'已写入指定的私密授权文件，涉及 {count} 条历史记录；终端未显示恢复码。')


if __name__=='__main__':main()
