"""New student-only practice bank routes; no shared-library aliases."""
from .identity import AccessError

PREFIX='/api/ict/practice/daily-bank/'
EXTRACT_PATH=PREFIX+'extract'


class DailyBankHTTP:
    def __init__(self,service,response):self.service,self.response=service,response

    @staticmethod
    def accepts(path):return path.startswith(PREFIX)

    def handle(self,method,path,query,token,data):
        action=path[len(PREFIX):]
        if method=='GET' and action=='item':
            if set(query)!={'id'} or not isinstance(query['id'],list) or len(query['id'])!=1:
                raise AccessError('invalid_query')
            return self.response(self.service.item(token,query['id'][0]))
        if query:raise AccessError('invalid_query')
        if method=='GET' and action=='items':return self.response(self.service.items(token))
        if method=='POST' and action in ('extract','confirm','check','reveal','assessment'):
            return self.response(getattr(self.service,action)(token,data))
        raise AccessError('not_found',404)
