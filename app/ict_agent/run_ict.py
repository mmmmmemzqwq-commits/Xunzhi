"""Explicit isolated ICT local startup. Never starts or changes the old application."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from . import agentarts_profile
from .local_store import LocalStore
from .key_vault import load_or_create_key
from .identity import IdentityService
from .classes import ClassService
from .scoped_records import ScopedRecords
from .web import make_server
from .workflow_web import WorkflowAPI
from .migrations import upgrade_to_v3


@dataclass
class Runtime:
    store:LocalStore
    identity:IdentityService
    classes:ClassService
    records:ScopedRecords
    workflow:WorkflowAPI|None=None


def build_runtime(workspace,*,initialize=False,upgrade=False,agentarts_launch=None):
    if initialize and upgrade:raise ValueError('initialize_and_upgrade_are_distinct')
    root=Path(workspace).absolute();app=Path(__file__).resolve().parents[1]
    resolved=root.resolve(strict=False)
    if resolved==app or resolved.is_relative_to(app):raise ValueError('application_workspace_forbidden')
    for p in (root,*root.parents):
        if p.is_symlink() or p.is_junction():raise ValueError('linked_workspace_forbidden')
    if agentarts_launch is not None:
        if type(agentarts_launch) is not agentarts_profile.VerifiedLaunch or initialize or upgrade:
            raise agentarts_profile.AgentArtsProfileError('agentarts_requires_isolated_startup')
        agentarts_launch.verify_workspace(resolved)
    if not root.exists():
        if not initialize:raise ValueError('explicit_initialization_required')
        root.mkdir(parents=True)
    path=root/'ict.sqlite3'
    if path.exists():
        key=load_or_create_key(root,create=False)
        store=LocalStore.open(root,db_path=path,key_id=hashlib.sha256(key).hexdigest())
    else:
        if not initialize:raise ValueError('explicit_initialization_required')
        key=load_or_create_key(root,create=True)
        store=LocalStore.create(root,db_path=path,key_id=hashlib.sha256(key).hexdigest())
    if upgrade and store.schema_version==2:
        upgrade_to_v3(store)
        store=LocalStore.open(root,db_path=path,key_id=hashlib.sha256(key).hexdigest())
    auth=IdentityService(store,server_key=key)
    installation=agentarts_launch.installation_for(store) if agentarts_launch is not None else None
    workflow=WorkflowAPI(store,auth,manual_points=True,agentarts=installation) if store.schema_version==3 else None
    return Runtime(store,auth,ClassService(store,auth,server_key=key,points=workflow.points if workflow else None),ScopedRecords(store,auth),workflow)


def main(argv=None):
    parser=argparse.ArgumentParser(description='循知ICT独立本地服务（默认不启用 AgentArts，不迁移旧库）')
    parser.add_argument('--workspace',type=Path,required=True)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--init',action='store_true',help='首次显式初始化独立库和OS保护的本地key')
    mode.add_argument('--upgrade',action='store_true',help='停止已确认拥有的旧ICT服务后，显式备份并升级已验证的local2；不迁移旧学习库')
    parser.add_argument('--port',type=int,help='本机回环端口；普通模式默认 8774，受控 AgentArts 工作空间默认 8790')
    parser.add_argument('--local-vision-port',type=int,help='可选本机视觉模型端口（固定127.0.0.1；不接云端）')
    parser.add_argument('--legacy-recovery',action='store_true',help='启用已登录学生的旧设备历史归档；不读取任何旧数据库')
    parser.add_argument('--practice-profile',help='工作空间中已核验的本地练习题源配置（相对路径）')
    parser.add_argument('--initialize-practice',action='store_true',help='首次显式创建独立练习数据库；不覆盖任何旧库')
    parser.add_argument('--agentarts-profile',help='已登记 AgentArts 启动选择器（隔离工作空间内的相对 JSON 路径）')
    args=parser.parse_args(argv)
    if args.port is None:args.port=8790 if args.agentarts_profile else 8774
    if args.initialize_practice and not args.practice_profile:parser.error('--initialize-practice requires --practice-profile')
    try:
        launch=None
        if args.agentarts_profile is not None:
            if (args.port==8786 or not 0<=args.port<=65535 or args.init or args.upgrade or args.legacy_recovery
                    or args.initialize_practice or args.local_vision_port is not None):
                raise agentarts_profile.AgentArtsProfileError('agentarts_requires_isolated_startup')
            launch=agentarts_profile.resolve_agentarts_profile(args.workspace,args.agentarts_profile)
        runtime=build_runtime(args.workspace,initialize=args.init,upgrade=args.upgrade,agentarts_launch=launch)
        if args.local_vision_port is not None:
            from .personal_papers import LocalPaperVision
            if runtime.workflow is None or args.local_vision_port==args.port:raise ValueError('invalid_local_vision_port')
            from .question_adoption import LocalQuestionClassifier
            model=LocalPaperVision(args.local_vision_port)
            runtime.workflow.personal_papers.provider=model
            runtime.workflow.questions.classifier=LocalQuestionClassifier(model)
            runtime.workflow.grading_assist.model=model
        extra={}
        if args.practice_profile:
            from .practice_runtime import activate_practice
            extra['practice']=activate_practice(runtime,args.practice_profile,initialize=args.initialize_practice)
        if args.legacy_recovery:
            from .practice_recovery import legacy_recovery_for
            extra['recovery']=legacy_recovery_for(runtime.store,runtime.identity)
        if launch is not None:
            extra['agentarts_dispatch']=True
        server=make_server(runtime.store,runtime.identity,runtime.classes,runtime.records,port=args.port,workflow=runtime.workflow,**extra)
    except agentarts_profile.AgentArtsProfileError as exc:
        parser.exit(2,'ICT AgentArts 未启动：'+str(exc)+'。\n')
    except (ValueError,OSError):parser.exit(2,'ICT启动失败：请检查独立目录、已存在库/key和端口；没有覆盖数据库。\n')
    startup=dict(url=f'http://127.0.0.1:{server.server_address[1]}/ict',pid=os.getpid(),mode='local',ai_connected=False)
    if launch is not None:startup['agentarts_source']=launch.installation.policy.execution_source
    print('ICT_LOCAL '+json.dumps(startup),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=='__main__':main()
