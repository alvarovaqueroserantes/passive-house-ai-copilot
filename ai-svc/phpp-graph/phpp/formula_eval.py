"""Cached-value formula evaluator, used to verify value-mediated join hops.

Why this exists
---------------
``resolve_index_lookup`` is a pattern-matcher: it accepts a formula only when
guard-unwrapping leaves ONE bare ``INDEX`` call, and it evaluates the row
selector with ``_eval_arith``, which refuses any function call. PHPP's dominant
shape is ``IFERROR(IF(cond, INDEX(...)*1000, IF(AND(...), INDEX(...)*1000,
SUM(...))), "")`` — arithmetic around the lookup and a real multi-branch
selector — and 6,573 of its formulas use VLOOKUP, which the matcher never tried
at all. Measured on the reference workbook: 304 of 17,211 consumers of 2-D
lookup tables resolved, 1.8%.

This module evaluates the whole expression against the workbook's CACHED values
and records every lookup hop taken. If the evaluated result reproduces the
cell's own cached value, every hop on that path is verified BY VALUE — a much
stronger check than matching a formula shape. Measured: 16,705 of 17,211
consumers reproduce exactly (97.1%) in ~2.2 s, yielding 5,273 verified hops from
2,930 distinct source cells.

It reads values only. It never writes, never touches the workbook, and adds no
edge to the compiled DAG.
"""
import re, math

class XlError(str):
    __slots__ = ()
NA = XlError("#N/A"); VALUE_ = XlError("#VALUE!"); REF = XlError("#REF!")
DIV0 = XlError("#DIV/0!"); NUM = XlError("#NUM!"); UNSUP = XlError("#UNSUPPORTED")

def iserr(v): return isinstance(v, XlError)

class Rng:
    __slots__ = ("sheet","r1","r2","c1","c2")
    def __init__(s,sheet,r1,r2,c1,c2): s.sheet,s.r1,s.r2,s.c1,s.c2=sheet,r1,r2,c1,c2
    def __repr__(s): return f"{s.sheet}!{colL(s.c1)}{s.r1}:{colL(s.c2)}{s.r2}"
    @property
    def nrows(s): return s.r2-s.r1+1
    @property
    def ncols(s): return s.c2-s.c1+1

def colI(col):
    n=0
    for ch in col: n=n*26+(ord(ch)-64)
    return n
#: `colL` is pure and its domain is a workbook's width — at most 16,384 distinct
#: values, and in practice a few hundred. It is called ~7.4 M times behind ONE
#: cold `analysis.forward_cone_membership`, so the loop below ran millions of
#: times to produce a few hundred distinct strings. Memoised: measured on the
#: real 592,804-node cache, this alone takes that cone from 6.744 s to 5.543 s.
_COL_L: dict = {}

def colL(i):
    out = _COL_L.get(i)
    if out is not None:
        return out
    n, out = i, ""
    while n>0:
        n,r=divmod(n-1,26); out=chr(65+r)+out
    _COL_L[i] = out
    return out

# ---------------- tokenizer ----------------
_TOK = re.compile(r"""
    (?P<str>"(?:[^"]|"")*")
  | (?P<sheetref>(?:'[^']+'|[A-Za-z_][A-Za-z0-9_.]*)!\$?[A-Z]{1,3}\$?[0-9]+(?::\$?[A-Z]{1,3}\$?[0-9]+)?)
  | (?P<sheetcol>(?:'[^']+'|[A-Za-z_][A-Za-z0-9_.]*)!\$?[A-Z]{1,3}:\$?[A-Z]{1,3})
  | (?P<func>[A-Za-z_][A-Za-z0-9_.]*\s*\()
  | (?P<cellrange>\$?[A-Z]{1,3}\$?[0-9]+:\$?[A-Z]{1,3}\$?[0-9]+)
  | (?P<cell>\$?[A-Z]{1,3}\$?[0-9]+)
  | (?P<name>[A-Za-z_][A-Za-z0-9_.]*)
  | (?P<num>[0-9]+\.?[0-9]*(?:[eE][+-]?[0-9]+)?|\.[0-9]+)
  | (?P<op><=|>=|<>|[-+*/^&=<>%(),:])
  | (?P<ws>\s+)
""", re.X)

def tokenize(s):
    toks=[]; i=0
    while i < len(s):
        m=_TOK.match(s,i)
        if not m: raise ValueError(f"tok fail at {i}: {s[i:i+30]!r}")
        i=m.end()
        k=m.lastgroup
        if k=="ws": continue
        toks.append((k,m.group()))
    toks.append(("eof",""))
    return toks

# ---------------- parser -> AST ----------------
class P:
    def __init__(s,toks,sheet): s.t=toks; s.i=0; s.sheet=sheet
    def peek(s): return s.t[s.i]
    def next(s): s.i+=1; return s.t[s.i-1]
    def expect(s,val):
        k,v=s.next()
        if v!=val: raise ValueError(f"expected {val} got {v}")
    def parse(s):
        n=s.cmp()
        if s.peek()[0]!="eof": raise ValueError(f"trailing {s.peek()}")
        return n
    def cmp(s):
        n=s.concat()
        while s.peek()[1] in ("=","<>","<",">","<=",">="):
            op=s.next()[1]; n=("bin",op,n,s.concat())
        return n
    def concat(s):
        n=s.add()
        while s.peek()[1]=="&":
            s.next(); n=("bin","&",n,s.add())
        return n
    def add(s):
        n=s.mul()
        while s.peek()[1] in ("+","-"):
            op=s.next()[1]; n=("bin",op,n,s.mul())
        return n
    def mul(s):
        n=s.pw()
        while s.peek()[1] in ("*","/"):
            op=s.next()[1]; n=("bin",op,n,s.pw())
        return n
    def pw(s):
        n=s.un()
        while s.peek()[1]=="^":
            s.next(); n=("bin","^",n,s.un())
        return n
    def un(s):
        if s.peek()[1] in ("-","+"):
            op=s.next()[1]; return ("un",op,s.un())
        return s.post()
    def post(s):
        n=s.prim()
        while s.peek()[1]=="%":
            s.next(); n=("un","%",n)
        return n
    def prim(s):
        k,v=s.next()
        if k=="num": return ("num",float(v))
        if k=="str": return ("str",v[1:-1].replace('""','"'))
        if k=="func":
            name=v[:-1].strip().upper()
            args=[]
            if s.peek()[1]==")": s.next(); return ("call",name,args)
            while True:
                if s.peek()[1] in (",",")"):
                    args.append(("empty",))
                else:
                    args.append(s.cmp())
                k2,v2=s.next()
                if v2==")": break
                if v2!=",": raise ValueError(f"bad arglist {v2}")
            return ("call",name,args)
        if k in ("sheetref","sheetcol","cellrange","cell"):
            return ("ref",v)
        if k=="name":
            up=v.upper()
            if up in ("TRUE","FALSE"): return ("bool",up=="TRUE")
            return ("nref",v)
        if v=="(":
            n=s.cmp(); s.expect(")"); return n
        raise ValueError(f"unexpected {k} {v!r}")

def parse(formula, sheet):
    return P(tokenize(formula), sheet).parse()

# ---------------- reference resolution ----------------
_CELL=re.compile(r"^\$?([A-Z]{1,3})\$?([0-9]+)$")
def resolve_ref(text, sheet, named):
    t=text.replace("$","")
    if "!" in t:
        sh,_,rest=t.rpartition("!"); sh=sh.strip().strip("'")
    else:
        sh,rest=sheet,t
    if ":" in rest:
        a,b=rest.split(":")
        ma,mb=_CELL.match(a),_CELL.match(b)
        if not ma or not mb: return None
        r1,r2=int(ma.group(2)),int(mb.group(2)); c1,c2=colI(ma.group(1)),colI(mb.group(1))
        return Rng(sh,min(r1,r2),max(r1,r2),min(c1,c2),max(c1,c2))
    m=_CELL.match(rest)
    if not m: return None
    return Rng(sh,int(m.group(2)),int(m.group(2)),colI(m.group(1)),colI(m.group(1)))

# ---------------- evaluation ----------------
#: How far a precomputed selector chain is followed, and the budget each hop gets.
_SELECTOR_DEPTH = 3
_SELECTOR_BUDGET = 4000


class Ctx:
    def __init__(s,nodes,named=None,budget=40000):
        s.nodes=nodes; s.named=named or {}; s.budget=budget
        s.reads={}; s.hops=[]; s.unsup=set(); s.ambiguous_key=False
        # `(nodes.get(coord) or {}).get("value")` builds a whole row and throws
        # it away on the next line. On the compact model that row is a FieldRow
        # object, 7.4 M of them behind one cold cone. A NodeStore or a FieldView
        # can read the one column directly; a plain dict cannot, and does not
        # need to — its rows are already plain dicts. Resolved ONCE here rather
        # than branched on per read.
        s._value_at = getattr(nodes, "value_at", None)
    def cellval(s,sheet,r,c):
        s.budget-=1
        if s.budget<0: raise BudgetError()
        coord=f"{sheet}!{colL(c)}{r}"
        va=s._value_at
        v=va(coord) if va is not None else (s.nodes.get(coord) or {}).get("value")
        s.reads[coord]=v
        return v

class BudgetError(Exception): pass

def num(v):
    if v is None: return 0.0
    if v=="": return VALUE_
    if isinstance(v,bool): return 1.0 if v else 0.0
    if isinstance(v,(int,float)): return float(v)
    if iserr(v): return v
    try: return float(str(v).strip())
    except Exception: return VALUE_

def txt(v):
    if v is None: return ""
    if isinstance(v,bool): return "TRUE" if v else "FALSE"
    if isinstance(v,float) and v==int(v): return str(int(v))
    return str(v)

def truthy(v):
    if iserr(v): return v
    if v is None or v=="": return False
    if isinstance(v,bool): return v
    if isinstance(v,(int,float)): return v!=0
    if isinstance(v,str):
        if v.upper()=="TRUE": return True
        if v.upper()=="FALSE": return False
        return VALUE_
    return bool(v)

def wildmatch(pat, s):
    if not isinstance(pat,str): return False
    if "*" not in pat and "?" not in pat:
        return isinstance(s,str) and s.strip().casefold()==pat.strip().casefold()
    rx="^"+re.escape(pat).replace(r"\*",".*").replace(r"\?",".")+"$"
    return isinstance(s,str) and re.match(rx,s.strip(),re.I) is not None

def keyeq(a,b):
    if isinstance(b,str) and ("*" in b or "?" in b): return wildmatch(b,a)
    if isinstance(a,str) and isinstance(b,str): return a.strip().casefold()==b.strip().casefold()
    if isinstance(a,(int,float)) and isinstance(b,(int,float)) and not isinstance(a,bool) and not isinstance(b,bool):
        return abs(float(a)-float(b))<=1e-9*max(1.0,abs(float(a)),abs(float(b)))
    return a==b

def deref(v, ctx):
    """Collapse a 1x1 Rng to its scalar; leave multi-cell ranges alone."""
    if isinstance(v,Rng):
        if v.nrows==1 and v.ncols==1: return ctx.cellval(v.sheet,v.r1,v.c1)
        return v
    return v

def flat(v, ctx):
    if isinstance(v,Rng):
        out=[]
        for r in range(v.r1,v.r2+1):
            for c in range(v.c1,v.c2+1):
                out.append(ctx.cellval(v.sheet,r,c))
        return out
    return [v]

def _selector_is_ambiguous(node, sheet, ctx, depth=0):
    """Whether a row/column selector hides an ambiguous MATCH.

    PHPP rarely inlines the lookup. The dominant shape is
    ``INDEX(Components!$G$13:$CJ$512, IW41, ...)``, where the selector is a
    PRECOMPUTED cell — so evaluating the consumer reads IW41's cached VALUE and
    never sees the MATCH inside IW41's own formula. The ambiguity that decides
    whether the hop identifies a row therefore lives one cell away, invisible.

    This follows that one hop: if the selector is a plain cell reference, its
    formula is evaluated in a throwaway context and the ambiguity flag is read
    back. Bounded to _SELECTOR_DEPTH hops so a chain of mirrors cannot spin.
    """
    if depth >= _SELECTOR_DEPTH or not isinstance(node, tuple) or node[0] != "ref":
        return False
    rg = resolve_ref(node[1], sheet, ctx.named)
    if rg is None or rg.nrows != 1 or rg.ncols != 1:
        return False
    coord = f"{rg.sheet}!{colL(rg.c1)}{rg.r1}"
    f = (ctx.nodes.get(coord) or {}).get("formula")
    if not isinstance(f, str) or not f.startswith("="):
        return False
    sub = Ctx(ctx.nodes, ctx.named, budget=_SELECTOR_BUDGET)
    try:
        ast = parse(f[1:].strip(), rg.sheet)
        ev(ast, rg.sheet, sub)
    except Exception:  # noqa: BLE001 - an unevaluable selector is not a claim
        return False
    if sub.ambiguous_key:
        return True
    # The selector may itself be a mirror of another cell holding the MATCH.
    return _selector_is_ambiguous(ast, rg.sheet, ctx, depth + 1)


def ev(node, sheet, ctx):
    k=node[0]
    if k=="num": return node[1]
    if k=="str": return node[1]
    if k=="bool": return node[1]
    if k=="empty": return None
    if k=="ref":
        rg=resolve_ref(node[1],sheet,ctx.named)
        if rg is None: return REF
        return rg
    if k=="nref":
        tgt=ctx.named.get(node[1]) or ctx.named.get(node[1].upper())
        if tgt is None:
            ctx.unsup.add("NAME:"+node[1]); return UNSUP
        rg=resolve_ref(tgt,sheet,{})
        return rg if rg is not None else REF
    if k=="un":
        op=node[1]; v=deref(ev(node[2],sheet,ctx),ctx)
        if iserr(v): return v
        n=num(v)
        if iserr(n): return n
        return -n if op=="-" else (n/100.0 if op=="%" else n)
    if k=="bin":
        op=node[1]
        a=deref(ev(node[2],sheet,ctx),ctx); b=deref(ev(node[3],sheet,ctx),ctx)
        if iserr(a): return a
        if iserr(b): return b
        if op=="&": return txt(a)+txt(b)
        if op in ("=","<>","<",">","<=",">="):
            if isinstance(a,str) or isinstance(b,str):
                if (a is None or a=="") and isinstance(b,str) or (b is None or b=="") and isinstance(a,str):
                    aa,bb=("" if a is None else a),("" if b is None else b)
                else:
                    aa,bb=a,b
                if isinstance(aa,str) and isinstance(bb,str):
                    aa,bb=aa.casefold(),bb.casefold()
                elif isinstance(aa,str)!=isinstance(bb,str):
                    # excel: numbers < text
                    if op=="=" : return False
                    if op=="<>": return True
                    return isinstance(bb,str) if op in ("<","<=") else isinstance(aa,str)
            else:
                aa,bb=(0.0 if a is None else num(a)),(0.0 if b is None else num(b))
                if iserr(aa): return aa
                if iserr(bb): return bb
            if op=="=":  return aa==bb
            if op=="<>": return aa!=bb
            if op=="<":  return aa<bb
            if op==">":  return aa>bb
            if op=="<=": return aa<=bb
            return aa>=bb
        x,y=num(a),num(b)
        if iserr(x): return x
        if iserr(y): return y
        if op=="+": return x+y
        if op=="-": return x-y
        if op=="*": return x*y
        if op=="/": return DIV0 if y==0 else x/y
        if op=="^":
            try: return x**y
            except Exception: return NUM
    if k=="call":
        return call(node[1],node[2],sheet,ctx)
    return UNSUP

def _arg(args,i,sheet,ctx,raw=False):
    if i>=len(args): return None
    v=ev(args[i],sheet,ctx)
    return v if raw else deref(v,ctx)

def call(name,args,sheet,ctx):
    A=lambda i,raw=False: _arg(args,i,sheet,ctx,raw)
    if name=="IF":
        c=truthy(A(0))
        if iserr(c): return c
        if c: return deref(A(1),ctx) if len(args)>1 else True
        return deref(A(2),ctx) if len(args)>2 else False
    if name=="IFERROR":
        v=A(0)
        return deref(A(1),ctx) if iserr(v) else v
    if name=="IFNA":
        v=A(0)
        return deref(A(1),ctx) if (iserr(v) and v=="#N/A") else v
    if name=="ISERROR": return iserr(A(0))
    if name=="ISERR": return iserr(A(0)) and A(0)!="#N/A"
    if name=="ISNA": v=A(0); return iserr(v) and v=="#N/A"
    if name=="ISNUMBER":
        v=A(0); return isinstance(v,(int,float)) and not isinstance(v,bool)
    if name=="ISTEXT": v=A(0); return isinstance(v,str) and not iserr(v)
    if name=="ISBLANK": v=A(0); return v is None
    if name=="AND":
        out=True
        for i in range(len(args)):
            for v in flat(ev(args[i],sheet,ctx),ctx):
                t=truthy(v)
                if iserr(t): return t
                out=out and t
        return out
    if name=="OR":
        out=False
        for i in range(len(args)):
            for v in flat(ev(args[i],sheet,ctx),ctx):
                t=truthy(v)
                if iserr(t): return t
                out=out or t
        return out
    if name=="NOT":
        t=truthy(A(0))
        return t if iserr(t) else (not t)
    if name in ("LEFT","RIGHT"):
        s=A(0); n=A(1)
        if iserr(s): return s
        s=txt(s); k=1 if n is None else num(n)
        if iserr(k): return k
        k=int(k)
        return s[:k] if name=="LEFT" else (s[-k:] if k else "")
    if name=="MID":
        s=txt(A(0)); st=num(A(1)); ln=num(A(2))
        if iserr(st) or iserr(ln): return VALUE_
        return s[int(st)-1:int(st)-1+int(ln)]
    if name=="LEN": return float(len(txt(A(0))))
    if name=="TRIM": return txt(A(0)).strip()
    if name in ("FIND","SEARCH"):
        nd=txt(A(0)); hay=txt(A(1)); start=1 if len(args)<3 else num(A(2))
        if iserr(start): return VALUE_
        if name=="SEARCH":
            i=hay.casefold().find(nd.casefold(),int(start)-1)
        else:
            i=hay.find(nd,int(start)-1)
        return NA if i<0 else float(i+1)
    if name=="VALUE":
        v=A(0)
        try: return float(str(txt(v)).strip().replace(",",""))
        except Exception: return VALUE_
    if name=="CHAR":
        n=num(A(0)); return VALUE_ if iserr(n) else chr(int(n))
    if name=="CODE":
        s=txt(A(0)); return float(ord(s[0])) if s else VALUE_
    if name in ("UPPER","LOWER"):
        s=txt(A(0)); return s.upper() if name=="UPPER" else s.lower()
    if name=="ROUND":
        x=num(A(0)); d=num(A(1))
        if iserr(x) or iserr(d): return VALUE_
        return round_half_up(x,int(d))
    if name in ("ROUNDUP","ROUNDDOWN"):
        x=num(A(0)); d=num(A(1))
        if iserr(x) or iserr(d): return VALUE_
        f=10**int(d)
        return (math.ceil(abs(x)*f)/f if name=="ROUNDUP" else math.floor(abs(x)*f)/f)*(1 if x>=0 else -1)
    if name=="INT":
        x=num(A(0)); return VALUE_ if iserr(x) else float(math.floor(x))
    if name=="ABS":
        x=num(A(0)); return VALUE_ if iserr(x) else abs(x)
    if name in ("SUM","MIN","MAX","AVERAGE","COUNT","COUNTA","PRODUCT"):
        vals=[]
        for i in range(len(args)):
            v=ev(args[i],sheet,ctx)
            if iserr(v): return v
            vals.extend(flat(v,ctx))
        nums=[float(x) for x in vals if isinstance(x,(int,float)) and not isinstance(x,bool)]
        if name=="COUNT": return float(len(nums))
        if name=="COUNTA": return float(len([x for x in vals if x is not None and x!=""]))
        if name=="SUM": return float(sum(nums))
        if not nums: return 0.0
        if name=="MIN": return min(nums)
        if name=="MAX": return max(nums)
        if name=="PRODUCT":
            p=1.0
            for x in nums: p*=x
            return p
        return sum(nums)/len(nums)
    if name in ("SMALL","LARGE"):
        v=ev(args[0],sheet,ctx)
        if iserr(v): return v
        vals=[float(x) for x in flat(v,ctx) if isinstance(x,(int,float)) and not isinstance(x,bool)]
        k=num(A(1))
        if iserr(k): return VALUE_
        k=int(k)
        if k<1 or k>len(vals): return NUM
        vals.sort(reverse=(name=="LARGE"))
        return vals[k-1]
    if name=="COUNTIF":
        rv=ev(args[0],sheet,ctx)
        if iserr(rv): return rv
        crit=A(1)
        return float(sum(1 for x in flat(rv,ctx) if _crit(x,crit)))
    if name=="SUMIF":
        rv=ev(args[0],sheet,ctx); crit=A(1)
        rng=flat(rv,ctx)
        sv=ev(args[2],sheet,ctx) if len(args)>2 else rv
        sums=flat(sv,ctx)
        tot=0.0
        for i,x in enumerate(rng):
            if _crit(x,crit) and i<len(sums) and isinstance(sums[i],(int,float)) and not isinstance(sums[i],bool):
                tot+=float(sums[i])
        return tot
    if name=="MATCH":
        key=deref(A(0),ctx)
        if iserr(key): return key
        rv=ev(args[1],sheet,ctx)
        if iserr(rv): return rv
        if not isinstance(rv,Rng): return VALUE_
        mtype=1.0 if len(args)<3 else num(A(2))
        if iserr(mtype): return VALUE_
        cells=[]
        if rv.nrows==1:
            cells=[(rv.r1,c) for c in range(rv.c1,rv.c2+1)]
        elif rv.ncols==1:
            cells=[(r,rv.c1) for r in range(rv.r1,rv.r2+1)]
        else: return NA
        if int(mtype)==0:
            # Exact MATCH returns the FIRST hit. When the key column holds it more
            # than once, the row this lands on is one of several that would
            # reproduce the cell's value equally well — so the hop is verified on
            # arithmetic and UNVERIFIED on row choice. Counted here, at the only
            # place that knows the key column, and surfaced on the hop so a caller
            # can refuse to build reachability on it.
            hit = None
            matches = 0
            for i,(r,c) in enumerate(cells):
                if keyeq(ctx.cellval(rv.sheet,r,c),key):
                    matches += 1
                    if hit is None: hit = float(i+1)
                    if matches > 1: break
            if hit is None: return NA
            if matches > 1: ctx.ambiguous_key = True
            return hit
        # approximate (assume ascending / descending)
        best=None
        kn=num(key)
        if iserr(kn): return NA
        for i,(r,c) in enumerate(cells):
            v=ctx.cellval(rv.sheet,r,c)
            if not isinstance(v,(int,float)) or isinstance(v,bool): continue
            if int(mtype)==1 and v<=kn: best=i+1
            if int(mtype)==-1 and v>=kn: best=i+1
        return float(best) if best else NA
    if name=="INDEX":
        rv=ev(args[0],sheet,ctx)
        if iserr(rv): return rv
        if not isinstance(rv,Rng): return VALUE_
        if len(args)==2:
            a1=A(1)
            if iserr(a1): return a1
            o=num(a1)
            if iserr(o): return VALUE_
            o=int(o)
            if rv.nrows==1: r,c=rv.r1,rv.c1+o-1
            elif rv.ncols==1: r,c=rv.r1+o-1,rv.c1
            else: return REF
        else:
            ro=A(1); co=A(2)
            if iserr(ro): return ro
            if iserr(co): return co
            rn=0.0 if ro is None else num(ro); cn=0.0 if co is None else num(co)
            if iserr(rn) or iserr(cn): return VALUE_
            rn,cn=int(rn),int(cn)
            if rn==0 or cn==0:
                # whole row/column -> return sub-range
                if rn==0 and cn>0: return Rng(rv.sheet,rv.r1,rv.r2,rv.c1+cn-1,rv.c1+cn-1)
                if cn==0 and rn>0: return Rng(rv.sheet,rv.r1+rn-1,rv.r1+rn-1,rv.c1,rv.c2)
                return rv
            r,c=rv.r1+rn-1,rv.c1+cn-1
        if not (rv.r1<=r<=rv.r2 and rv.c1<=c<=rv.c2): return REF
        coord=f"{rv.sheet}!{colL(c)}{r}"
        v=ctx.cellval(rv.sheet,r,c)
        amb = ctx.ambiguous_key
        if not amb:
            sel = args[1] if len(args) > 1 else None
            amb = _selector_is_ambiguous(sel, sheet, ctx)
        ctx.hops.append({"kind":"INDEX","target":coord,"table":repr(rv),"value":v,
                         "ambiguous_key":amb})
        ctx.ambiguous_key=False
        return v
    if name in ("VLOOKUP","HLOOKUP"):
        key=deref(A(0),ctx)
        if iserr(key): return key
        rv=ev(args[1],sheet,ctx)
        if iserr(rv): return rv
        if not isinstance(rv,Rng): return VALUE_
        a2=A(2)
        if iserr(a2): return a2
        idx=num(a2)
        if iserr(idx): return VALUE_
        idx=int(idx)
        exact = True
        if len(args)>3:
            t=A(3)
            tt=truthy(t)
            exact = (tt is False)
        else:
            exact = False
        if name=="VLOOKUP":
            keycells=[(r,rv.c1) for r in range(rv.r1,rv.r2+1)]
        else:
            keycells=[(rv.r1,c) for c in range(rv.c1,rv.c2+1)]
        hit=None
        ambiguous=False
        if exact:
            # Same rule as exact MATCH: VLOOKUP takes the first hit, so a repeated
            # key means the row is not pinned by the value that reproduced.
            matches=0
            for i,(r,c) in enumerate(keycells):
                if keyeq(ctx.cellval(rv.sheet,r,c),key):
                    matches+=1
                    if hit is None: hit=i
                    if matches>1: break
            ambiguous = matches>1
        else:
            kn=num(key)
            if iserr(kn): return NA
            for i,(r,c) in enumerate(keycells):
                v=ctx.cellval(rv.sheet,r,c)
                if isinstance(v,(int,float)) and not isinstance(v,bool) and v<=kn: hit=i
                elif isinstance(v,str) and isinstance(key,str) and v.casefold()<=key.casefold(): hit=i
            # An approximate lookup selects a BAND, not an identity. Treat it as
            # ambiguous for attribution purposes: a neighbouring key would land on
            # the same row.
            ambiguous = True
        if hit is None: return NA
        if name=="VLOOKUP":
            r,c=rv.r1+hit, rv.c1+idx-1
        else:
            r,c=rv.r1+idx-1, rv.c1+hit
        if not (rv.r1<=r<=rv.r2 and rv.c1<=c<=rv.c2): return REF
        coord=f"{rv.sheet}!{colL(c)}{r}"
        v=ctx.cellval(rv.sheet,r,c)
        ctx.hops.append({"kind":name,"target":coord,"table":repr(rv),"key":key,"value":v,
                         "ambiguous_key":ambiguous})
        return v
    if name=="OFFSET":
        rv=ev(args[0],sheet,ctx)
        if not isinstance(rv,Rng): return VALUE_
        ro=num(A(1)); co=num(A(2))
        if iserr(ro) or iserr(co): return VALUE_
        h = int(num(A(3))) if len(args)>3 and A(3) is not None else rv.nrows
        w = int(num(A(4))) if len(args)>4 and A(4) is not None else rv.ncols
        r1=rv.r1+int(ro); c1=rv.c1+int(co)
        return Rng(rv.sheet,r1,r1+h-1,c1,c1+w-1)
    if name in ("N","T"):
        v=A(0)
        return num(v) if name=="N" else (v if isinstance(v,str) else "")
    if name=="EXP":
        x=num(A(0)); return VALUE_ if iserr(x) else math.exp(x)
    if name in ("LN","LOG10","SQRT"):
        x=num(A(0))
        if iserr(x) or x<=0: return NUM
        return math.log(x) if name=="LN" else (math.log10(x) if name=="LOG10" else math.sqrt(x))
    # ── W4.8: the block chosen by MEASUREMENT, not by a wish list ──────────────
    #
    # Measured 2026-09-08 on a 4,000-cell random sample of the reference
    # workbook's 303,319 formula cells: 78.3 % verified, and of the ~1,000 that
    # did not, the unsupported names were
    #
    #     COS 476 · SIN 394 · ACOS 28 · PI 26 · SUMPRODUCT 24 · SUMIFS 18
    #     MOD 18 · LINEST 8 · ATAN 5 · SIGN 3 · COUNTIFS 2 · ROW 1
    #
    # NINE HUNDRED AND TWENTY-FOUR OF THEM ARE TRIGONOMETRY. PHPP computes solar
    # geometry per window per orientation per month, so `COS` and `SIN` alone
    # appear in 79,831 cells. Everything else is a long tail.
    #
    # WHAT THIS BUYS AND WHAT IT DOES NOT. `formula_eval` verifies a HOP in
    # `explain_number` and `find_levers` — "does this cell's formula reproduce
    # its cached value?" — so an unsupported function makes a hop unverified,
    # never wrong. The KPI a customer reads still comes from LibreOffice
    # recalculating their own workbook, behind `verified_baseline`, and nothing
    # here touches that path.
    #
    # LINEST STAYS OUT, deliberately. It is a least-squares regression returning
    # an array, and 8 cells is not worth a second implementation of a numerical
    # routine whose disagreement with Excel would be invisible — those cells stay
    # honestly unverified. Same for TREND and FORECAST.
    if name in ("SIN", "COS", "TAN", "ASIN", "ACOS", "ATAN", "SINH", "COSH",
                "TANH", "RADIANS", "DEGREES"):
        x = num(A(0))
        if iserr(x):
            return VALUE_
        try:
            return {
                "SIN": math.sin, "COS": math.cos, "TAN": math.tan,
                "ASIN": math.asin, "ACOS": math.acos, "ATAN": math.atan,
                "SINH": math.sinh, "COSH": math.cosh, "TANH": math.tanh,
                "RADIANS": math.radians, "DEGREES": math.degrees,
            }[name](x)
        except (ValueError, OverflowError):
            # `ASIN(2)` and `ACOS(-1.5)` raise here; Excel answers `#NUM!`. An
            # explicit domain check stood above this for one commit and was
            # removed: the mutation that deleted it left every test green,
            # because this clause was already doing the work. Two guards for one
            # behaviour is one guard that rots unnoticed.
            return NUM
    if name == "ATAN2":
        # EXCEL REVERSES THE ARGUMENTS. `ATAN2(x, y)` in Excel is `atan2(y, x)`
        # in every C-derived library, and getting it the other way round is a
        # silent quadrant error rather than an exception.
        x, y = num(A(0)), num(A(1))
        if iserr(x) or iserr(y):
            return VALUE_
        if x == 0 and y == 0:
            return DIV0
        return math.atan2(y, x)
    if name == "PI":
        return math.pi
    if name == "MOD":
        x, y = num(A(0)), num(A(1))
        if iserr(x) or iserr(y):
            return VALUE_
        if y == 0:
            return DIV0
        # Excel's MOD takes the sign of the DIVISOR, which is Python's `%` and
        # not C's `fmod`.
        return math.fmod(x, y) + (y if math.fmod(x, y) and (x < 0) != (y < 0) else 0.0)
    if name == "SIGN":
        x = num(A(0))
        return VALUE_ if iserr(x) else float((x > 0) - (x < 0))
    if name == "POWER":
        x, y = num(A(0)), num(A(1))
        if iserr(x) or iserr(y):
            return VALUE_
        try:
            out = x ** y
        except (OverflowError, ZeroDivisionError):
            return NUM
        return NUM if isinstance(out, complex) else float(out)
    if name == "LOG":
        x = num(A(0))
        base = 10.0 if len(args) < 2 else num(A(1))
        if iserr(x) or iserr(base):
            return VALUE_
        if x <= 0 or base <= 0 or base == 1:
            return NUM
        return math.log(x, base)
    if name == "TRUNC":
        x = num(A(0))
        d = 0.0 if len(args) < 2 else num(A(1))
        if iserr(x) or iserr(d):
            return VALUE_
        f = 10 ** int(d)
        return float(math.trunc(x * f) / f)
    if name in ("ROW", "COLUMN", "ROWS", "COLUMNS"):
        v = A(0, raw=True) if args else None
        if name in ("ROWS", "COLUMNS"):
            if not isinstance(v, Rng):
                return VALUE_
            return float(v.nrows if name == "ROWS" else v.ncols)
        # ROW()/COLUMN() with no argument mean "this cell", which this evaluator
        # does not know: it is handed a formula, not a position. Unsupported is
        # the honest answer -- one cell in the sample -- rather than a plausible
        # number.
        if not isinstance(v, Rng):
            ctx.unsup.add(name)
            return UNSUP
        # `Rng` is 1-BASED on both axes (`colI("A")` is 1, and
        # `nrows == r2 - r1 + 1`), so there is nothing to add. The first
        # version added one and reported `ROW(B2)` as 3.
        return float(v.r1 if name == "ROW" else v.c1)
    if name == "COUNTBLANK":
        v = ev(args[0], sheet, ctx)
        if iserr(v):
            return v
        return float(sum(1 for x in flat(v, ctx) if x is None or x == ""))
    if name == "SUMPRODUCT":
        cols = []
        for i in range(len(args)):
            v = ev(args[i], sheet, ctx)
            if iserr(v):
                return v
            cols.append(flat(v, ctx))
        if not cols:
            return 0.0
        width = min(len(c) for c in cols)
        total = 0.0
        for i in range(width):
            product = 1.0
            for col in cols:
                x = col[i]
                # A NON-NUMBER IS A ZERO, not a skip and not an error. Excel
                # coerces text and blanks to 0 inside SUMPRODUCT, which is what
                # makes the criteria idiom `SUMPRODUCT((A:A="x")*B:B)` work.
                product *= (float(x) if isinstance(x, (int, float))
                            and not isinstance(x, bool) else
                            (1.0 if x is True else 0.0))
            total += product
        return total
    if name in ("SUMIFS", "COUNTIFS", "AVERAGEIFS"):
        # SUMIFS(sum_range, crit_range1, crit1, ...) — the sum range comes FIRST,
        # unlike SUMIF where it comes last. COUNTIFS has no sum range at all.
        if name == "COUNTIFS":
            sums, pairs_from = None, 0
        else:
            sv = ev(args[0], sheet, ctx)
            if iserr(sv):
                return sv
            sums, pairs_from = flat(sv, ctx), 1
        pairs = []
        i = pairs_from
        while i + 1 < len(args):
            rv = ev(args[i], sheet, ctx)
            if iserr(rv):
                return rv
            pairs.append((flat(rv, ctx), A(i + 1)))
            i += 2
        if not pairs:
            return 0.0
        width = min(len(rng) for rng, _ in pairs)
        if sums is not None:
            width = min(width, len(sums))
        hits, total = 0, 0.0
        for j in range(width):
            if all(_crit(rng[j], crit) for rng, crit in pairs):
                hits += 1
                if sums is not None:
                    x = sums[j]
                    if isinstance(x, (int, float)) and not isinstance(x, bool):
                        total += float(x)
        if name == "COUNTIFS":
            return float(hits)
        if name == "AVERAGEIFS":
            return DIV0 if hits == 0 else total / hits
        return total
    ctx.unsup.add(name)
    return UNSUP

def _crit(x, crit):
    if isinstance(crit,str):
        m=re.match(r"^(<=|>=|<>|<|>|=)(.*)$",crit)
        if m:
            op,val=m.group(1),m.group(2)
            try: v=float(val)
            except Exception: v=val
            if isinstance(v,float) and isinstance(x,(int,float)) and not isinstance(x,bool):
                return {"<":x<v,">":x>v,"<=":x<=v,">=":x>=v,"=":x==v,"<>":x!=v}[op]
            return {"=":x==val,"<>":x!=val}.get(op,False)
        return wildmatch(crit,x) if ("*" in crit or "?" in crit) else keyeq(x,crit)
    return keyeq(x,crit)

def round_half_up(x,d):
    f=10**d
    return math.floor(abs(x)*f+0.5)/f*(1 if x>=0 else -1)

def reproduces(cand, target, tol=1e-6):
    if isinstance(cand,Rng): return False
    if iserr(cand):
        # an Excel error is a legitimate reproduced value: the cache stores the
        # error text ("#N/A"), so error-in == error-out is a verified evaluation.
        return isinstance(target,str) and target.strip()==str(cand)
    if cand is None:
        # a blank cell dereferenced in a value context is 0 in Excel
        return target is None or target=="" or target==0
    if cand=="":
        return target is None or target==""
    if isinstance(cand,bool) or isinstance(target,bool): return bool(cand)==bool(target)
    if isinstance(cand,(int,float)) and isinstance(target,(int,float)):
        scale=max(1.0,abs(float(cand)),abs(float(target)))
        return abs(float(cand)-float(target))<=tol*scale
    if isinstance(cand,str) and isinstance(target,str):
        return cand.strip()==target.strip()
    return cand==target

def evaluate_cell(coord, nodes, named=None, budget=60000):
    node=nodes.get(coord)
    if not node: return None
    f=node.get("formula")
    if not isinstance(f,str) or not f.startswith("="): return None
    sheet=coord.rpartition("!")[0]
    ctx=Ctx(nodes,named,budget)
    try:
        ast=parse(f[1:].strip(),sheet)
    except Exception as e:
        return {"status":"parse-error","err":str(e)[:120],"ctx":ctx}
    try:
        v=ev(ast,sheet,ctx)
    except BudgetError:
        return {"status":"budget","ctx":ctx}
    except RecursionError:
        return {"status":"recursion","ctx":ctx}
    except Exception as e:
        return {"status":"eval-error","err":f"{type(e).__name__}: {e}"[:140],"ctx":ctx}
    v=deref(v,ctx)
    ok=reproduces(v,node.get("value"))
    if ok:
        return {"status":"verified","value":v,"cached":node.get("value"),"ctx":ctx}
    if iserr(v):
        return {"status":"err:"+str(v),"value":v,"cached":node.get("value"),"ctx":ctx}
    return {"status":"mismatch","value":v,"cached":node.get("value"),"ctx":ctx}
