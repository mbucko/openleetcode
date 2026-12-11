import importlib.util
import inspect
import json
import math
import os
import re
import sys
import time
import traceback

from typing import get_args
from typing import get_origin

from treenode import TreeNode

ANY_VALUE = "*"
# Floating point results match when they are within this distance.
FLOAT_TOLERANCE = 1e-5


def build_tree(values):
    if not values or values[0] is None:
        return None

    root = TreeNode(values[0])
    queue = [root]
    index = 1

    while queue and index < len(values):
        node = queue.pop(0)

        if index < len(values) and values[index] is not None:
            node.left = TreeNode(values[index])
            queue.append(node.left)
        index += 1

        if index < len(values) and values[index] is not None:
            node.right = TreeNode(values[index])
            queue.append(node.right)
        index += 1

    return root


def parse_typed_value(value, annotation):
    if annotation is inspect._empty:
        raise ValueError("All Python solution parameters and returns need type hints.")
    return coerce_value(json.loads(value), annotation)


def coerce_value(raw, annotation):
    if annotation is TreeNode:
        return build_tree(raw) if isinstance(raw, list) else None

    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is list:
        if len(args) != 1:
            raise ValueError(f"Unsupported list annotation: {annotation}")
        return [coerce_value(item, args[0]) for item in raw]

    return raw


def serialize_tree(root):
    if root is None:
        return []

    result = []
    queue = [root]
    while queue:
        node = queue.pop(0)
        if node is None:
            result.append(None)
            continue
        result.append(node.val)
        queue.append(node.left)
        queue.append(node.right)

    while result and result[-1] is None:
        result.pop()
    return result


def serialize_value(value):
    if value is None:
        return "None"
    if isinstance(value, TreeNode):
        return serialize_tree(value)
    if isinstance(value, list):
        return [serialize_value(item) for item in value]
    return value


def values_match(actual, expected):
    if isinstance(actual, list) and isinstance(expected, list):
        return (len(actual) == len(expected) and
                all(values_match(a, e) for a, e in zip(actual, expected)))
    if isinstance(actual, float) or isinstance(expected, float):
        if isinstance(actual, bool) or isinstance(expected, bool):
            return False
        if not isinstance(actual, (int, float)) or not isinstance(expected, (int, float)):
            return False
        return math.isclose(actual, expected, rel_tol=0.0, abs_tol=FLOAT_TOLERANCE)
    return actual == expected


def compare_values(actual, expected):
    actual, expected = serialize_value(actual), serialize_value(expected)
    # Problems that accept "the answer in any order" set this variable.
    if (os.environ.get("OPENLEETCODE_ANY_ORDER") == "1"
            and isinstance(actual, list) and isinstance(expected, list)):
        actual = sorted(actual, key=json.dumps)
        expected = sorted(expected, key=json.dumps)
    return values_match(actual, expected)


def get_testcase_name(filename):
    base = os.path.basename(filename)
    if base.endswith(".test"):
        return base[:-5]
    return base


def read_lines(filename):
    with open(filename, "r", encoding="utf-8") as handle:
        return [line.rstrip("\n") for line in handle]


def get_test_files(test_dir_name, testcase_name):
    if testcase_name.lower() != "all":
        filename = os.path.join(test_dir_name, testcase_name + ".test")
        if not os.path.isfile(filename):
            raise FileNotFoundError(f"Testcase file does not exist: {filename}")
        return [filename]

    # Testcases starting with '_' (like the UI's custom testcase) only run
    # when requested by name.
    test_files = []
    for entry in os.listdir(test_dir_name):
        if entry.endswith(".test") and not entry.startswith("_"):
            test_files.append(os.path.join(test_dir_name, entry))

    def sort_key(path):
        return [
            int(text) if text.isdigit() else text.lower()
            for text in re.split(r"([0-9]+)", os.path.basename(path))
        ]

    return sorted(test_files, key=sort_key)


# Returns the Solution class and the path of the file it was loaded from.
def load_solution_class():
    expected = os.environ.get("OPENLEETCODE_EXPECTED") == "1"
    filename = "solution_expected.py" if expected else "solution.py"
    filepath = os.path.join(os.getcwd(), filename)

    spec = importlib.util.spec_from_file_location("openleetcode_solution", filepath)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load solution module from {filepath}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    solution_class = getattr(module, "Solution", None)
    if solution_class is None:
        raise RuntimeError(f"Solution class not found in {filename}")
    return solution_class, filepath


def get_solution_method(solution):
    methods = []
    for name, method in inspect.getmembers(solution, predicate=callable):
        if name.startswith("_"):
            continue
        if getattr(method, "__self__", None) is not solution:
            continue
        methods.append((name, method))

    if len(methods) != 1:
        raise RuntimeError("Solution must define exactly one public method.")
    return methods[0]


# Describes an error raised by the solution, including the line in the
# solution file where it happened.
def describe_runtime_error(error, solution_file):
    message = f"{type(error).__name__}: {error}"
    frames = [
        frame for frame in traceback.extract_tb(error.__traceback__)
        if os.path.abspath(frame.filename) == os.path.abspath(solution_file)
    ]
    if frames:
        frame = frames[-1]
        message += f"\n  Line {frame.lineno} in {frame.name}: {frame.line}"
    return message


def failed_result(testcase_file_name, reason, expected="", actual=""):
    return {
        "status": "Failed",
        "testcase_name": get_testcase_name(testcase_file_name),
        "reason": reason,
        "expected": expected,
        "actual": actual,
        "testcase_file": testcase_file_name,
    }


# Runs one testcase and returns its complete result. Errors raised by the
# solution propagate to the caller.
def run_test(solution_class, testcase_file_name):
    solution = solution_class()
    method_name, method = get_solution_method(solution)
    signature = inspect.signature(method)
    testcase_name = get_testcase_name(testcase_file_name)

    lines = read_lines(testcase_file_name)
    expected_testcase_size = len(signature.parameters) + 1
    if len(lines) != expected_testcase_size:
        return failed_result(
            testcase_file_name,
            "Incorrect number of parameters specified in the testcase file. "
            "Must specify one line per parameter + one line for expected output. "
            f"Found: {len(lines)} Expected: {expected_testcase_size}.",
        )

    expected_str = lines[-1]
    arg_lines = lines[:-1]
    parameters = list(signature.parameters.values())
    parsed_args = [
        parse_typed_value(arg_lines[index], parameter.annotation)
        for index, parameter in enumerate(parameters)
    ]

    actual = method(*parsed_args)
    if expected_str == ANY_VALUE:
        return {
            "status": "Skipped",
            "testcase_name": testcase_name,
            "actual": serialize_value(actual),
        }

    expected = parse_typed_value(expected_str, signature.return_annotation)
    if compare_values(actual, expected):
        return {"status": "Success", "testcase_name": testcase_name}

    return failed_result(
        testcase_file_name,
        "Mismatch between expected and actual output.",
        serialize_value(expected),
        serialize_value(actual),
    )


def main():
    if len(sys.argv) < 4:
        print(
            f"Usage: {sys.argv[0]} <testcase directory> <results output file> "
            "<testcase name>",
            file=sys.stderr,
        )
        return 1

    test_dir_name = sys.argv[1]
    results_file_name = sys.argv[2]
    testcase_name = sys.argv[3]

    start = time.time()
    tests_json = []
    success = True

    try:
        solution_class, solution_file = load_solution_class()
        test_files = get_test_files(test_dir_name, testcase_name)
        for testcase_file in test_files:
            try:
                test_json = run_test(solution_class, testcase_file)
            except Exception as error:
                # An error raised by the solution fails this testcase and
                # stops the run, like a runtime error on LeetCode.
                message = describe_runtime_error(error, solution_file)
                tests_json.append(failed_result(testcase_file,
                                                f"Runtime error: {message}"))
                print(message, file=sys.stderr)
                success = False
                break
            tests_json.append(test_json)
            if test_json["status"] == "Failed":
                success = False
    except Exception as error:
        tests_json.append({
            "status": "Failed",
            "testcase_name": testcase_name,
            "reason": "Exception occurred.",
            "expected": "",
            "actual": "",
            "testcase_file": test_dir_name,
        })
        print(str(error), file=sys.stderr)
        success = False

    json_obj = {
        "duration_ms": int((time.time() - start) * 1000),
        "testcase_filter_name": testcase_name,
        "status": "Ok" if success else "Failed",
        "tests": tests_json,
    }

    with open(results_file_name, "w", encoding="utf-8") as handle:
        json.dump(json_obj, handle, indent=4)

    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
