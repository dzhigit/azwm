import pytest

from azvm.app import execute_isolated, execute_lua


def test_lua_runtime_removes_unsafe_globals():
    result = execute_lua(
        """
        function execute(input)
            return {
                io = io == nil,
                os = os == nil,
                package = package == nil,
                debug = debug == nil,
                python = python == nil,
                coroutine = coroutine == nil,
                dofile = dofile == nil,
                loadfile = loadfile == nil,
                load = load == nil,
                require = require == nil,
                collectgarbage = collectgarbage == nil
            }
        end
        """,
        {},
    )

    assert result == {
        "io": True,
        "os": True,
        "package": True,
        "debug": True,
        "python": True,
        "coroutine": True,
        "dofile": True,
        "loadfile": True,
        "load": True,
        "require": True,
        "collectgarbage": True,
    }


def test_isolated_lua_execution_enforces_instruction_limit():
    with pytest.raises(ValueError, match="instruction_limit_exceeded"):
        execute_isolated(
            """
            function execute(input)
                local value = 0
                while true do
                    value = value + 1
                end
            end
            """,
            {},
        )


def test_isolated_lua_execution_enforces_memory_limit():
    with pytest.raises(ValueError, match="memory_limit_exceeded"):
        execute_isolated(
            """
            function execute(input)
                local value = string.rep("x", 16777216)
                return #value
            end
            """,
            {},
        )


def test_isolated_lua_execution_drains_large_worker_result():
    result = execute_isolated(
        """
        function execute(input)
            return string.rep("x", 262144)
        end
        """,
        {},
    )

    assert isinstance(result, str)
    assert len(result) == 262144


def test_lua_runtime_limits_multi_return_tuple_items():
    with pytest.raises(ValueError, match="result_too_large"):
        execute_lua(
            """
            function execute(input)
                local values = {}
                for index = 1, 2001 do
                    values[index] = index
                end
                return table.unpack(values)
            end
            """,
            {},
        )
