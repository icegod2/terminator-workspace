from . import Field, Provider


class Command(Provider):
    """Anything else: a command line the user typed for this terminal."""
    key = "command"
    label = "自訂指令"
    icon = "$"
    group = "main"
    fields = (Field("line", "自訂指令", "還原時執行，例如 npm run dev"),)

    def title(self, data, ctx=None):
        return str(data.get("line", ""))

    def describe(self, data, ctx=None):
        return f"$ {self.title(data)}"

    def validate(self, data):
        line = data.get("line")
        if not isinstance(line, str) or not line.strip():
            return "指令不可空白"
        if any(ord(c) < 32 or ord(c) == 127 for c in line):
            return "指令只能有一行"
        return None

    def launch(self, data, ctx):
        return data["line"], None
