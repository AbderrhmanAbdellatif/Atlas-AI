"""Independent P3A-01 exact-structure, round-trip and hashing acceptance."""
import ast,dataclasses,inspect,random,textwrap
from decimal import Decimal as D,localcontext,ROUND_HALF_EVEN,ROUND_FLOOR,ROUND_CEILING,Inexact,Rounded,InvalidOperation,FloatOperation
import pytest
from app.backtest.config import canonical_decimal_text,config_hash
from test_phase3_review import config

CONTEXTS=[(p,r,c) for p in [1,6,9,28,60] for r in [ROUND_HALF_EVEN,ROUND_FLOOR,ROUND_CEILING] for c in [0,1]]
SOURCE=['10','10.0','1E+1','1000','1E+3','0','-0','0.0','-0.000','0E+10000','-0E-10000','1E-18','1E-60','1E+10000','1E-10000','-1E+10000','-1E-10000','1000.000','-1000.5000','99999999999999999999.999999999999999999','1234567890'*12+'.'+'9876543210'*12,'10.'+'0'*59+'1','1.'+'0'*27+'1','1.'+'0'*99+'1']
VALUES=[D(s) for s in SOURCE]
rng=random.Random(319260)
for _ in range(250):
    digits=tuple(rng.randrange(10) for _ in range(rng.randrange(1,180)))
    VALUES.append(D((rng.randrange(2),digits,rng.randrange(-250,251))))

def oracle(v):
    # Independent CPython fixed-point formatter; no use of the production
    # tuple/string algorithm, and round-trip is separately asserted.
    if v.is_zero():return '0'
    text=format(v,'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text

EXPECTED=[oracle(v) for v in VALUES]

def state(c):return (c.prec,c.rounding,c.capitals,c.Emin,c.Emax,c.clamp,dict(c.flags),dict(c.traps))

def apply(c,variant):
    c.prec,c.rounding,c.capitals=variant
    c.Emin=0;c.Emax=0;c.clamp=1
    for t in [Inexact,Rounded,InvalidOperation]:c.traps[t]=True
    c.flags[FloatOperation]=True;c.flags[Rounded]=True

@pytest.mark.parametrize('variant',CONTEXTS)
def test_lossless_roundtrip_equivalence_and_distinctness_under_context(variant):
    with localcontext() as context:
        apply(context,variant);before=state(context)
        rendered=[]
        for value,expected in zip(VALUES,EXPECTED):
            original=value.as_tuple()
            actual=canonical_decimal_text(value)
            assert actual==expected
            assert D(actual)==value
            assert value.as_tuple()==original and 'E' not in actual and 'e' not in actual
            assert state(context)==before
            rendered.append(actual)
        for group in [('10','10.0','1E+1'),('1000','1E+3'),('0','-0','0.0','-0.000')]:
            assert len({canonical_decimal_text(D(x)) for x in group})==1
        pairs=[('10','10.'+'0'*59+'1'),('1','1.'+'0'*27+'1'),('1','1.'+'0'*99+'1'),('1E-18','1E-60')]
        assert all(canonical_decimal_text(D(a))!=canonical_decimal_text(D(b)) for a,b in pairs)
        by_text={}
        for value,actual in zip(VALUES,rendered):
            if actual in by_text:assert by_text[actual]==value
            by_text[actual]=value
        assert state(context)==before

@pytest.mark.parametrize('variant',CONTEXTS)
def test_exact_config_and_nested_tuple_list_dict_hashing(variant):
    a=D('10');b=D('10.'+'0'*59+'1')
    first=config(initial_capital=D('1E+3'),min_order_quote=b,fee_bps=D('-0'))
    equivalent=dataclasses.replace(first,initial_capital=D('1000.000'),fee_bps=D('0.00'))
    parameters={'a':D('1E-60'),'list':[D('-0'),{'pair':(D('1E+3'),b)}],'tuple':(D('100.00'),[D('1E-18')])}
    same={'a':D('0.'+'0'*59+'1'),'list':[D('0.00'),{'pair':(D('1000.00'),b)}],'tuple':(D('1E+2'),[D('.000000000000000001')])}
    identity={'name':'qa-exact','version':'1','parameters':parameters}
    reference=config_hash(first,identity)
    with localcontext() as context:
        apply(context,variant);before=state(context)
        assert a!=b and first.canonical()['min_order_quote']==oracle(b)
        assert config_hash(first,identity)==reference
        assert config_hash(equivalent,{**identity,'parameters':same})==reference
        assert config_hash(dataclasses.replace(first,min_order_quote=a),identity)!=reference
        changed={**identity,'parameters':{**parameters,'list':[D('-0'),{'pair':(D('1E+3'),a)}]}}
        assert config_hash(first,changed)!=reference
        assert type(first).from_canonical(first.canonical())==first
        assert state(context)==before

def test_canonicalizer_source_has_no_decimal_arithmetic_or_context_access():
    tree=ast.parse(textwrap.dedent(inspect.getsource(canonical_decimal_text)))
    attributes={n.func.attr for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)}
    assert attributes=={'is_finite','as_tuple','pop','join'}
    names={n.id for n in ast.walk(tree) if isinstance(n,ast.Name)}
    assert not names&{'getcontext','localcontext','deterministic','normalize','quantize','format','float'}
    for n in ast.walk(tree):
        # Boolean 'not value.is_finite()' is validation, not Decimal arithmetic.
        if isinstance(n,ast.BinOp) or (isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub,ast.Invert))):
            assert not any(isinstance(c,ast.Name) and c.id=='value' for c in ast.walk(n))

def test_nonfinite_rejection_does_not_raise_decimal_flags():
    with localcontext() as c:
        apply(c,(1,ROUND_CEILING,0));before=state(c)
        for literal in ['NaN','sNaN','Infinity','-Infinity']:
            with pytest.raises(ValueError):canonical_decimal_text(D(literal))
            assert state(c)==before
