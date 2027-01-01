"""Read members of a large remote zip with HTTP range requests instead of a full download."""
from collections import OrderedDict
import io
import time
import urllib.error
import urllib.request


class RangeFile(io.RawIOBase):
    def __init__(self,url,size,budget=256*1024**2):self.url=url;self.length=size;self.position=0;self.cache=OrderedDict();self.downloaded=0;self.budget=budget;self.requests=[]
    def readable(self):return True
    def seekable(self):return True
    def tell(self):return self.position
    def seek(self,offset,whence=0):
        pos=offset if whence==0 else self.position+offset if whence==1 else self.length+offset
        if pos<0:raise ValueError('Negative file position')
        self.position=pos;return pos
    def fetch(self,start,end):
        count=end-start+1
        if self.downloaded+count>self.budget:raise ValueError('Download limit exceeded')
        # Zenodo rate limits are observed explicitly; no parallel request flood.
        if self.requests and time.monotonic()-self.requests[-1]<.5:time.sleep(.5-(time.monotonic()-self.requests[-1]))
        request=urllib.request.Request(self.url,headers={'Range':f'bytes={start}-{end}','User-Agent':'dataset-preparation'})
        for attempt in range(4):
            self.requests.append(time.monotonic())
            try:
                with urllib.request.urlopen(request,timeout=90) as response:
                    if response.status!=206 or response.headers.get('Content-Range')!=f'bytes {start}-{end}/{self.length}':raise ValueError('Server did not honor the exact bounded range')
                    data=response.read(count+1)
                if len(data)!=count:raise OSError('Incomplete public dataset range')
                break
            except urllib.error.HTTPError as e:
                if attempt==3 or e.code not in (429,500,502,503,504):raise
                delay=e.headers.get('Retry-After','')
                time.sleep(min(60,int(delay)) if delay.isdigit() else 2**attempt)
            except OSError:
                if attempt==3:raise
                time.sleep(2**attempt)
        self.downloaded+=len(data);return data
    def read(self,n=-1):
        n=self.length-self.position if n<0 else min(n,self.length-self.position)
        if n<=0:return b''
        if n>1024**2:
            data=self.fetch(self.position,self.position+n-1);self.position+=n;return data
        parts=[]
        while n:
            block=self.position//(1024**2);start=block*1024**2
            if block not in self.cache:
                self.cache[block]=self.fetch(start,min(start+1024**2,self.length)-1)
                while len(self.cache)>16:self.cache.popitem(last=False)
            self.cache.move_to_end(block);data=self.cache[block];offset=self.position-start;take=min(n,len(data)-offset);parts.append(data[offset:offset+take]);self.position+=take;n-=take
        return b''.join(parts)
