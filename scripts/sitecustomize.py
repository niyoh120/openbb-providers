"""Acceptance-run sandbox: import via ``PYTHONPATH`` before any CLI process starts.

- redirect ``~`` into the probe profile so ``~/.openbb_platform`` never
  resolves to the real user directory;
- an audit hook blocks ``.env`` opens, writes outside the probe root and all
  non-local sockets (the CLI can only reach the loopback mock upstream);
- installs the simulated upstreams when ``FA_PROBE_FIXTURE=1``.
"""

import os
import pathlib
import sys

# ``openbb-build`` runs under this PYTHONPATH too (with the fixture variables
# unset), so every probe variable is optional here.
_USER_DIR = pathlib.Path(os.environ.get("FA_PROBE_HOME", os.path.expanduser("~"))) / "user"
_ROOT = str(_USER_DIR.parent.parent)

_original_expanduser = os.path.expanduser


def expanduser(path):
    if isinstance(path, str) and (path == "~" or path.startswith("~/")):
        return str(_USER_DIR) + path[1:]
    return _original_expanduser(path)


os.path.expanduser = expanduser


def audit(event, args):
    if event == "open" and isinstance(args[0], (str, bytes)):
        path = pathlib.Path(os.fsdecode(args[0])).absolute()
        # Real user settings (~/.openbb_platform outside probe) and any dotenv
        # file outside the probe's own ~/.openbb_platform/.env are blocked.
        in_probe_openbb = ".openbb_platform" in path.parts and path.is_relative_to(_USER_DIR)
        if (path.name == ".env" and not in_probe_openbb) or (
            ".openbb_platform" in path.parts and not path.is_relative_to(_USER_DIR)
        ):
            raise PermissionError("probe blocks real user settings and dotenv")
        flags = args[2]
        writable = flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        if writable and not path.is_relative_to(_ROOT) and str(path) != "/dev/null":
            raise PermissionError(f"probe write outside sandbox: {path}")
    if event in {"socket.getaddrinfo", "socket.connect"}:
        addr = args[0] if event == "socket.getaddrinfo" else args[1]
        if isinstance(addr, tuple):
            addr = addr[0]
        if addr not in (None, "::1", "localhost", "127.0.0.1"):
            raise PermissionError(f"probe forbids outbound connection: {addr}")


sys.addaudithook(audit)

if os.environ.get("FA_PROBE_FIXTURE") == "1":
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import akshare_probe_fixture
    import optionsflow_probe_fixture

    akshare_probe_fixture.install_akshare_stub()
    optionsflow_probe_fixture.install_optionsflow_stub()

    def _point_futunn_at_mock() -> None:
        """Repoint the openbb_futunn URL constants at the loopback mock.

        The public web endpoints have no environment override, so the probe
        rewrites the module constants (import happens later, inside the CLI
        run; the setattr below lands through the import hook).
        """
        port = os.environ["FA_PROBE_UPSTREAM_PORT"]
        search = f"http://127.0.0.1:{port}/news_search"
        flash = f"http://127.0.0.1:{port}/get-flash-list"

        import importlib.abc
        import importlib.machinery
        import importlib.util

        class _FutuURLFinder(importlib.abc.MetaPathFinder):
            """Serve openbb_futunn.source from its file with the two URLs rewritten.

            Loading goes through ``SourceFileLoader.exec_module`` directly, so
            the finder itself is removed from ``meta_path`` first and the real
            import machinery never re-enters it.
            """

            _handled = False

            def find_spec(self, fullname, path=None, target=None):
                if fullname != "openbb_futunn.source" or self._handled:
                    return None
                # ``PathFinder`` resolves a dotted name only through the parent
                # package's ``__path__`` (the plain-name form with ``path=None``
                # searches ``sys.path`` entries, where a site-packages submodule
                # is never found).
                parent = sys.modules.get("openbb_futunn")
                search_path = path if path is not None else getattr(parent, "__path__", None)
                spec = importlib.machinery.PathFinder.find_spec("source", search_path)
                if spec is None or spec.loader is None or not hasattr(spec.loader, "get_source"):
                    return None
                self._handled = True
                spec.name = "openbb_futunn.source"

                origin = importlib.machinery.SourceFileLoader("openbb_futunn.source", spec.loader.path)

                class _RewrittenLoader(importlib.abc.Loader):
                    def create_module(self, spec):
                        # module_from_spec dispatches back to spec.loader.create_module
                        # (this method): swap in the origin loader for the creation
                        # step so the bootstrap code sees a plain source loader.
                        spec.loader = origin
                        try:
                            try:
                                sys.meta_path.remove(finder)
                            except ValueError:
                                pass
                            module = importlib.util.module_from_spec(spec)
                        finally:
                            spec.loader = self
                            if finder not in sys.meta_path:
                                sys.meta_path.insert(0, finder)
                        return module

                    def exec_module(self, module):
                        try:
                            sys.meta_path.remove(finder)
                        except ValueError:
                            pass
                        try:
                            origin.exec_module(module)
                        finally:
                            if finder not in sys.meta_path:
                                sys.meta_path.insert(0, finder)
                        module.NEWS_SEARCH_URL = search
                        module.FLASH_LIST_URL = flash

                spec.loader = _RewrittenLoader()
                return spec

        finder = _FutuURLFinder()
        sys.meta_path.insert(0, finder)

    _point_futunn_at_mock()
