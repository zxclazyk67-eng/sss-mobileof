# sss Mobile IDE — Android/Kivy
import re, time, random

class Diag:
    def __init__(self, lineno, col, msg, level="error", line_text=""):
        self.lineno, self.col, self.msg = lineno, col, msg
        self.level, self.line_text = level, line_text

    def render(self, fname="sss"):
        mark = "✗" if self.level == "error" else "⚠"
        head = f"{mark} {fname}:{self.lineno}:{self.col+1}: {self.level}: {self.msg}"
        if not self.line_text:
            return head
        return f"{head}\n    {self.line_text}\n    {' ' * self.col}^"


class CompileError(Exception):
    def __init__(self, diags):
        self.diags = diags if isinstance(diags, list) else [diags]
        super().__init__(str(self.diags[0]))


def _strip_comment(raw: str) -> str:
    in_str = False
    i = 0
    while i < len(raw):
        c = raw[i]
        if c == '"' and (i == 0 or raw[i-1] != '\\'):
            in_str = not in_str
        elif c == '#' and not in_str:
            before = raw[:i].rstrip()
            toks = before.split()
            if toks and toks[-1] in ('think', 'log', 'echo'):
                i += 1
                continue
            return raw[:i].rstrip()
        i += 1
    return raw


def _unescape(s: str) -> str:
    return (s.replace('\\"', '"').replace('\\n', '\n')
             .replace('\\t', '\t').replace('\\\\', '\\'))


def tokenize_echo(s: str):
    tokens = []
    i, n = 0, len(s)
    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        if s[i] == '"':
            i += 1
            buf = []
            while i < n and s[i] != '"':
                if s[i] == '\\' and i + 1 < n:
                    nxt = s[i+1]
                    buf.append({'n': '\n', 't': '\t', 'r': '\r',
                                '"': '"', '\\': '\\'}.get(nxt, '\\' + nxt))
                    i += 2
                else:
                    buf.append(s[i]); i += 1
            if i >= n:
                raise ValueError("не закрыта кавычка")
            i += 1
            tokens.append(('str', ''.join(buf)))
        else:
            start = i
            while i < n and not s[i].isspace():
                i += 1
            word = s[start:i]
            if word == 'x':          tokens.append(('x', None))
            elif word == 'mem':      tokens.append(('mem', None))
            elif word.startswith('#') and len(word) > 1:
                tokens.append(('named', word[1:]))
            else:
                raise ValueError(f"неизвестный токен: {word!r}")
    return tokens


OPEN_RE = re.compile('^@(\\w+)(?:\\*(\\d+))?@$')

CLOSE_RE = re.compile('^(\\w+)@$')

IF_NUM_RE = re.compile('^if\\s+x\\s*(<=|>=|==|!=|<|>)\\s*(-?\\d+)$')

IF_STR_RE = re.compile('^if\\s+mem\\s*(==|!=)\\s*"((?:[^"\\\\]|\\\\.)*)"$')

WH_NUM_RE = re.compile('^while\\s+x\\s*(<=|>=|==|!=|<|>)\\s*(-?\\d+)$')

WH_STR_RE = re.compile('^while\\s+mem\\s*(==|!=)\\s*"((?:[^"\\\\]|\\\\.)*)"$')

RAND_RE = re.compile('^rand\\s+(\\d+)$')

WAIT_RE = re.compile('^wait\\s+(\\d+)$')

STEP_LIMIT = 1000000

def parse(src: str):
    errors, warnings, normalized = [], [], []
    root = []
    stack = [(root, None)]
    ran_seen = False
    indent = 0

    def fail(ln, col, msg, text):
        errors.append(Diag(ln, col, msg, "error", text))

    for lineno, raw in enumerate(src.splitlines(), 1):
        line = _strip_comment(raw).strip()
        col_offset = raw.find(line) if line else 0
        if not line:
            continue

        if line == 'ran':
            if ran_seen:
                fail(lineno, col_offset, "'ran' уже была объявлена", raw); continue
            if len(stack) > 1:
                fail(lineno, col_offset, "'ran' нельзя писать внутри блока", raw); continue
            if root:
                fail(lineno, col_offset, "до 'ran' не должно быть команд", raw); continue
            ran_seen = True
            normalized.append("ran  # точка входа")
            continue

        if not ran_seen:
            fail(lineno, col_offset,
                 f"программа должна начинаться с 'ran' (найдено: {line!r})", raw)
            continue

        m = OPEN_RE.match(line)
        if m:
            name, rep = m.group(1), int(m.group(2) or 1)
            if rep < 1:
                fail(lineno, col_offset, "повтор должно быть ≥1", raw); continue
            children = []
            stack[-1][0].append(('group', rep, children, lineno))
            stack.append((children, ('group', name)))
            normalized.append("  " * indent + f"@group {name} *{rep}@")
            indent += 1
            continue

        m = CLOSE_RE.match(line)
        if m:
            name = m.group(1)
            if len(stack) == 1:
                fail(lineno, col_offset, f"'{name}@' без открытия", raw); continue
            if stack[-1][1] != ('group', name):
                fail(lineno, col_offset,
                     f"'{name}@' не соответствует открытому блоку", raw); continue
            stack.pop(); indent = max(0, indent - 1)
            normalized.append("  " * indent + f"{name}@")
            continue

        matched = False
        for regex, kind, argtype in [
            (IF_NUM_RE, 'if',    'num'),
            (WH_NUM_RE, 'while', 'num'),
            (IF_STR_RE, 'if',    'str'),
            (WH_STR_RE, 'while', 'str'),
        ]:
            m = regex.match(line)
            if m:
                op = m.group(1)
                val = int(m.group(2)) if argtype == 'num' else _unescape(m.group(2))
                children = []
                stack[-1][0].append((kind, op, val, children, lineno))
                stack.append((children, (kind,)))
                disp = val if argtype == 'num' else f'"{val}"'
                tgt = 'x' if argtype == 'num' else 'mem'
                normalized.append("  " * indent + f"{kind} {tgt} {op} {disp}")
                indent += 1
                matched = True
                break
        if matched:
            continue

        if line == 'end':
            if len(stack) == 1:
                fail(lineno, col_offset, "'end' без открытия блока", raw); continue
            if stack[-1][1] not in (('if',), ('while',)):
                fail(lineno, col_offset,
                     f"'end' не может закрыть {stack[-1][1]}", raw); continue
            stack.pop(); indent = max(0, indent - 1)
            normalized.append("  " * indent + "end")
            continue

        toks = line.split()
        cmd = toks[0]

        if cmd == 'caunt':
            if len(toks) != 2:
                fail(lineno, col_offset, "caunt требует аргумент", raw); continue
            op, val = toks[1][0], toks[1][1:]
            if op not in '+-*/%=':
                fail(lineno, col_offset + line.find(' '),
                     f"неизвестный оператор '{op}'", raw); continue
            try:
                val = int(val)
            except ValueError:
                fail(lineno, col_offset + line.find(toks[1]),
                     f"'{val}' не число", raw); continue
            stack[-1][0].append(('caunt', op, val, lineno))
            normalized.append("  " * indent + f"caunt {op}{val}")

        elif cmd == 'think':
            if len(toks) == 1:
                stack[-1][0].append(('think', None, lineno))
                normalized.append("  " * indent + "think -> mem")
            else:
                arg = toks[1]
                if arg == '5':
                    stack[-1][0].append(('think', 'x', lineno))
                    normalized.append("  " * indent + "think 5 -> x")
                elif arg.startswith('#') and len(arg) > 1:
                    stack[-1][0].append(('think', arg[1:], lineno))
                    normalized.append("  " * indent + f"think -> mem_{arg[1:]}")
                else:
                    fail(lineno, col_offset + line.find(arg),
                         f"think {arg} — недопустимо", raw)

        elif cmd == 'say':
            stack[-1][0].append(('say', lineno))
            normalized.append("  " * indent + "say")

        elif cmd == 'stop':
            stack[-1][0].append(('stop', lineno))
            normalized.append("  " * indent + "stop")

        elif cmd == 'log':
            if len(toks) == 1:
                stack[-1][0].append(('log', None, lineno))
                normalized.append("  " * indent + "log")
            else:
                arg = toks[1]
                if arg == 'last':
                    stack[-1][0].append(('log', 'last', lineno))
                    normalized.append("  " * indent + "log last")
                elif arg == 'count':
                    stack[-1][0].append(('log', 'count', lineno))
                    normalized.append("  " * indent + "log count")
                elif arg.startswith('#') and len(arg) > 1:
                    stack[-1][0].append(('log', arg[1:], lineno))
                    normalized.append("  " * indent + f"log -> mem_{arg[1:]}")
                else:
                    fail(lineno, col_offset + line.find(arg),
                         f"log {arg} — недопустимо", raw)

        elif cmd == 'echo':
            rest = line[len('echo'):].strip()
            if not rest:
                fail(lineno, col_offset, "echo требует аргумент", raw); continue
            try:
                tokens = tokenize_echo(rest)
            except ValueError as e:
                fail(lineno, col_offset, f"echo: {e}", raw); continue
            stack[-1][0].append(('echo', tokens, lineno))
            parts = [f'"{v}"' if k == 'str' else
                     "x" if k == 'x' else
                     "mem" if k == 'mem' else f"#{v}"
                     for k, v in tokens]
            normalized.append("  " * indent + "echo " + " ".join(parts))

        elif cmd == 'rand':
            m = RAND_RE.match(line)
            if not m:
                fail(lineno, col_offset, "rand требует число", raw); continue
            n = int(m.group(1))
            if n == 0:
                fail(lineno, col_offset, "rand 0 недопустимо", raw); continue
            stack[-1][0].append(('rand', n, lineno))
            normalized.append("  " * indent + f"rand 0..{n-1}")

        elif cmd == 'wait':
            m = WAIT_RE.match(line)
            if not m:
                fail(lineno, col_offset, "wait требует миллисекунды", raw); continue
            ms = int(m.group(1))
            stack[-1][0].append(('wait', ms, lineno))
            normalized.append("  " * indent + f"wait {ms} мс")

        else:
            fail(lineno, col_offset, f"неизвестная команда '{cmd}'", raw)

    if not ran_seen:
        line0 = src.splitlines()[0] if src.splitlines() else ""
        errors.append(Diag(1, 0, "в программе отсутствует команда 'ran'",
                           "error", line0))
    if len(stack) != 1:
        warnings.append(Diag(len(src.splitlines()) or 1, 0,
                             f"не закрыт блок {stack[-1][1]}", "warn"))
    if errors:
        raise CompileError(errors)
    return root, warnings, normalized


class StopRequested(Exception):
    pass


class Machine:
    def __init__(self, ask, should_stop=None):
        self.x = 0
        self.mem = ""
        self.mem_named = {}
        self.ask = ask
        self.should_stop = should_stop or (lambda: False)
        self.out = []
        self.stop = False
        self.steps = 0
        self.journal = []
        self.rng = random.Random()

    def say(self, s): self.out.append(str(s))

    def _check(self, op, val):
        if isinstance(val, int):
            if op == '<':  return self.x < val
            if op == '>':  return self.x > val
            if op == '<=': return self.x <= val
            if op == '>=': return self.x >= val
            if op == '==': return self.x == val
            if op == '!=': return self.x != val
        else:
            if op == '==': return self.mem == val
            if op == '!=': return self.mem != val
        return False

    def run(self, nodes):
        for node in nodes:
            if self.stop or self.should_stop():
                if self.should_stop(): raise StopRequested()
                break
            self.steps += 1
            if self.steps > STEP_LIMIT:
                raise RuntimeError(f"Превышен лимит шагов ({STEP_LIMIT})")
            kind = node[0]

            if kind == 'caunt':
                _, op, v, _ = node
                if   op == '+': self.x += v
                elif op == '-': self.x -= v
                elif op == '*': self.x *= v
                elif op == '/':
                    if v == 0: raise RuntimeError("Деление на 0")
                    self.x //= v
                elif op == '%':
                    if v == 0: raise RuntimeError("Деление на 0")
                    self.x %= v
                elif op == '=': self.x = v
                self.say(self.x)

            elif kind == 'think':
                _, target, _ = node
                if target == 'x':
                    s = self.ask("Число: ", "number")
                    try: self.x = int(s)
                    except ValueError: self.x = 0
                    self.journal.append(("Число", str(self.x)))
                    self.say(self.x)
                elif target is None:
                    self.mem = self.ask("Ввод: ", "text")
                    self.journal.append(("Ввод", self.mem))
                else:
                    v = self.ask(f"{target}: ", "text")
                    self.mem_named[target] = v
                    self.journal.append((target, v))

            elif kind == 'say':
                self.say(self.mem)

            elif kind == 'log':
                _, t, _ = node
                if t is None:
                    if self.journal:
                        for i, (p, v) in enumerate(self.journal, 1):
                            self.say(f"{i}) {p}: {v}")
                    else:
                        self.say("(журнал пуст)")
                elif t == 'last':
                    self.say(self.journal[-1][1] if self.journal else "(журнал пуст)")
                elif t == 'count':
                    self.say(len(self.journal))
                else:
                    joined = " | ".join(v for _, v in self.journal)
                    self.mem_named[t] = joined
                    self.say(joined)

            elif kind == 'echo':
                _, tokens, _ = node
                parts = []
                for tk, tv in tokens:
                    if tk == 'str':   parts.append(tv)
                    elif tk == 'x':   parts.append(str(self.x))
                    elif tk == 'mem': parts.append(self.mem)
                    else:             parts.append(self.mem_named.get(tv, ''))
                self.say("".join(parts))

            elif kind == 'rand':
                _, n, _ = node
                self.x = self.rng.randrange(n)
                self.say(self.x)

            elif kind == 'wait':
                _, ms, _ = node
                time.sleep(ms / 1000.0)

            elif kind == 'stop':
                self.stop = True

            elif kind == 'group':
                _, rep, children, _ = node
                for _ in range(rep):
                    if self.should_stop(): raise StopRequested()
                    self.run(children)
                    if self.stop: break

            elif kind == 'if':
                _, op, val, children, _ = node
                if self._check(op, val):
                    self.run(children)

            elif kind == 'while':
                _, op, val, children, _ = node
                while self._check(op, val):
                    if self.should_stop(): raise StopRequested()
                    self.steps += 1
                    if self.steps > STEP_LIMIT:
                        raise RuntimeError(f"Превышен лимит шагов ({STEP_LIMIT})")
                    self.run(children)
                    if self.stop: break


from kivy.app import App
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.filechooser import FileChooserListView
from kivy.uix.scrollview import ScrollView
from kivy.core.window import Window
import threading, os

class InputPopup(Popup):
    def __init__(self, prompt, on_ok, **kw):
        super().__init__(title=prompt, size_hint=(.9,.32), **kw)
        self.cb=on_ok
        box=BoxLayout(orientation='vertical', padding=12, spacing=10)
        self.field=TextInput(multiline=False, size_hint_y=.55, font_size='18sp')
        box.add_widget(self.field)
        b=Button(text='Подтвердить', size_hint_y=.4)
        b.bind(on_release=self.ok); box.add_widget(b); self.content=box
        Clock.schedule_once(lambda dt:setattr(self.field,'focus',True),.2)
    def ok(self,*a): self.cb(self.field.text); self.dismiss()

class FilePopup(Popup):
    def __init__(self, save, callback, **kw):
        super().__init__(title='Сохранить файл' if save else 'Открыть файл', size_hint=(.96,.9), **kw)
        self.save=save; self.callback=callback
        box=BoxLayout(orientation='vertical',spacing=8,padding=8)
        self.fc=FileChooserListView(path=App.get_running_app().user_data_dir, filters=['*.sss','*.txt','*'], size_hint_y=.82)
        box.add_widget(self.fc)
        self.name=TextInput(text='program.sss', multiline=False, size_hint_y=None,height='42dp')
        if save: box.add_widget(self.name)
        row=BoxLayout(size_hint_y=None,height='46dp',spacing=8)
        b=Button(text='Отмена'); b.bind(on_release=lambda *_:self.dismiss()); row.add_widget(b)
        b=Button(text='Выбрать'); b.bind(on_release=self.go); row.add_widget(b)
        box.add_widget(row); self.content=box
    def go(self,*a):
        path=self.fc.selection[0] if self.fc.selection else self.fc.path
        if self.save:
            path=os.path.join(path,self.name.text) if os.path.isdir(path) else path
            if not path.endswith('.sss'): path += '.sss'
        self.callback(path); self.dismiss()

class SSSApp(App):
    def build(self):
        self.title='sss — мобильная IDE'; self.running=False; self.stop_flag=False; self.current_path=''
        Window.clearcolor=(.055,.065,.085,1)
        root=BoxLayout(orientation='vertical',padding=8,spacing=7)
        head=BoxLayout(size_hint_y=None,height='42dp',spacing=6)
        title=Label(text='[b]sss[/b]  [color=8ab4f8]Mobile IDE[/color]',markup=True,font_size='19sp',halign='left')
        head.add_widget(title)
        for txt,fn in [('Новый',self.new),('Открыть',self.open_file),('Сохранить',self.save_file)]:
            b=Button(text=txt,size_hint_x=None,width='88dp'); b.bind(on_release=fn); head.add_widget(b)
        root.add_widget(head)
        self.editor=TextInput(text='# Пример на языке sss\nran\necho "Привет! Я загадал число 0..9."\nrand 10\n\nwhile x > 0\n  echo "Считаю: " x\n  wait 200\n  caunt -1\nend\n\necho "Пуск!"\nthink #name\nif mem != ""\n  echo "Привет, " #name "!"\nend\n',font_name='RobotoMono',font_size='15sp',multiline=True,undo=True,background_color=(.09,.105,.14,1),foreground_color=(.88,.91,.96,1),cursor_color=(.4,.7,1,1),padding=10)
        root.add_widget(self.editor)
        actions=BoxLayout(size_hint_y=None,height='48dp',spacing=7)
        self.run_btn=Button(text='▶ Запустить',background_color=(.12,.42,.28,1)); self.run_btn.bind(on_release=self.run_code); actions.add_widget(self.run_btn)
        self.stop_btn=Button(text='■ Стоп',background_color=(.5,.18,.2,1)); self.stop_btn.bind(on_release=self.stop_code); actions.add_widget(self.stop_btn)
        check=Button(text='Проверить'); check.bind(on_release=self.check_code); actions.add_widget(check)
        root.add_widget(actions)
        root.add_widget(Label(text='Вывод программы',size_hint_y=None,height='25dp',halign='left'))
        self.output=TextInput(readonly=True,multiline=True,size_hint_y=.34,font_size='14sp',background_color=(.035,.045,.06,1),foreground_color=(.65,.9,.72,1),padding=8)
        root.add_widget(self.output)
        self.status=Label(text='Готово',size_hint_y=None,height='24dp',font_size='12sp',halign='left'); root.add_widget(self.status)
        return root
    def append(self,s): self.output.text += str(s)+'\n'
    def new(self,*a): self.editor.text='ran\n\necho "Привет, sss!"\n'; self.current_path=''; self.status.text='Новый файл'
    def open_file(self,*a): FilePopup(False,self._read).open()
    def _read(self,path):
        try:
            with open(path,'r',encoding='utf-8') as f:self.editor.text=f.read()
            self.current_path=path; self.status.text='Открыт: '+os.path.basename(path)
        except Exception as e:self.append('Ошибка открытия: '+str(e))
    def save_file(self,*a):
        if self.current_path:self._write(self.current_path)
        else:FilePopup(True,self._write).open()
    def _write(self,path):
        try:
            with open(path,'w',encoding='utf-8') as f:f.write(self.editor.text)
            self.current_path=path; self.status.text='Сохранено: '+os.path.basename(path)
        except Exception as e:self.append('Ошибка сохранения: '+str(e))
    def check_code(self,*a):
        try:
            tree,warn,norm=parse(self.editor.text)
            self.output.text='Проверка пройдена.\n'+('\n'.join(x.render() for x in warn) if warn else 'Ошибок нет.')
            self.status.text='Синтаксис корректен'
        except CompileError as e:
            self.output.text='\n'.join(x.render() for x in e.diags); self.status.text='Найдены ошибки'
        except Exception as e:self.output.text='Ошибка: '+str(e)
    def ask(self,prompt,kind='text'):
        event=threading.Event(); value=['']
        def done(v):value[0]=v;event.set()
        Clock.schedule_once(lambda dt:InputPopup(prompt,done).open(),0)
        event.wait(); return value[0]
    def run_code(self,*a):
        if self.running:return
        self.running=True; self.stop_flag=False; self.output.text=''; self.run_btn.text='Выполняется…'; code=self.editor.text
        threading.Thread(target=self.worker,args=(code,),daemon=True).start()
    def worker(self,code):
        try:
            tree,warn,norm=parse(code)
            machine=Machine(self.ask,should_stop=lambda:self.stop_flag)
            machine.run(tree)
            for line in machine.out:Clock.schedule_once(lambda dt,x=line:self.append(x),0)
            for line in warn:Clock.schedule_once(lambda dt,x=line:self.append(x.render()),0)
        except CompileError as e:
            for d in e.diags:Clock.schedule_once(lambda dt,x=d:self.append(x.render()),0)
        except StopRequested:Clock.schedule_once(lambda dt:self.append('Выполнение остановлено.'),0)
        except Exception as e:Clock.schedule_once(lambda dt,x=e:self.append('Ошибка: '+str(x)),0)
        finally:Clock.schedule_once(lambda dt:self.finish(),0)
    def stop_code(self,*a):self.stop_flag=True;self.status.text='Остановка…'
    def finish(self):self.running=False;self.run_btn.text='▶ Запустить';self.status.text='Выполнение завершено'

if __name__=='__main__':SSSApp().run()
