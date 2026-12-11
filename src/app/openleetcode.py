# openleetcode.py

import argparse
import filecmp
import json
import logger
import os
import re
import shutil
import subprocess
import sys

import testrunner
import functionextractor
import resultsvalidator

TESTCAST_OUTPUT_DIR = "testcase_output"
VALIDATION_SCHEMA_FILE_NAME = "results_validation_schema.json"
SUPPORTED_LANGUAGES = ["cpp", "python"]
# Template files the user edits; never overwritten once they exist.
STARTER_FILES = {"solution.py", "solution_expected.py",
                 "solution.cpp", "solution_expected.cpp"}

# Results of problems marked "any_order" in metadata.json are compared
# ignoring the order of the returned list. Only the order of the top-level
# list is ignored; nested lists (for problems like Subsets) are out of scope
# for now. The runners read this variable.
ANY_ORDER_ENV = "OPENLEETCODE_ANY_ORDER"

def isAnyOrder(problem_dir):
    metadata_file = os.path.join(problem_dir, "metadata.json")
    if not os.path.isfile(metadata_file):
        return False
    with open(metadata_file, "r") as f:
        return bool(json.load(f).get("any_order", False))

# The problem's LeetCode number from its metadata.json.
def problemNumber(problems_dir, problem):
    metadata_file = os.path.join(problems_dir, problem, "metadata.json")
    with open(metadata_file, "r") as f:
        return json.load(f)["number"]

def naturalSort(s):
    return [int(text) if text.isdigit() else text.lower()
            for text in re.split('([0-9]+)', s)]

def run(command, directory):
    logger.log("Running command: " + command)
    result = subprocess.run(command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        shell=True,
                        cwd=directory)
    logger.log(result.stdout.decode('utf-8'))
    if result.returncode != 0:
        logger.log(f"Error running the command: {command}")
    return result.returncode

def getExeExtension():
    if os.name == 'posix':
        return ""
    elif os.name == 'nt':
        return ".exe"
    else:
        return ""

def get_validation_schema_file(openleetcode_dir):
    candidate_paths = [
        os.path.abspath(os.path.join(openleetcode_dir, VALIDATION_SCHEMA_FILE_NAME)),
        os.path.abspath(os.path.join(openleetcode_dir, "..", "schema",
                                     VALIDATION_SCHEMA_FILE_NAME)),
    ]

    for candidate in candidate_paths:
        if os.path.isfile(candidate):
            return candidate

    return candidate_paths[0]

def build_cpp(build_dir, src_dir, run_expected_tests):
    if not os.path.isfile(os.path.join(build_dir, "CMakeCache.txt")):
        print("CMakeCache.txt does not exist. Running CMake to configure the ")
        if run(f"cmake -B {build_dir}  -DCMAKE_BUILD_TYPE=Debug", src_dir) != 0:
            print(logger.red(f"CMake failed!"))
            sys.exit(1)
    else:
        print("CMakeCache.txt exists. Skipping CMake configuration.")

    # Only build the solution being tested, so errors in the user's solution
    # don't break runs of the expected solution.
    target = "solution_expected_cpp" if run_expected_tests else "solution_cpp"

    if run(f"cmake --build . --config Debug --target {target} -j",
           build_dir) != 0:
        print(logger.red("Build failed!"))
        sys.exit(1)

    if run(f"cmake --install . --config Debug --component {target} -v",
           build_dir) != 0:
        print(logger.red("Cmake install failed!"))
        sys.exit(1)

    bin_dir = os.path.abspath(os.path.join(src_dir, "bin"))

    if not os.path.isdir(bin_dir):
        print(logger.red(f"The bin directory {bin_dir} does not exist. Check "
                          "the problem_builds_dir and problem arguments."))
        sys.exit(1)

    exe_file = os.path.abspath(os.path.join(
        bin_dir, target + getExeExtension()))

    if not os.path.isfile(exe_file):
        print(logger.red(f"The file {exe_file} does not exist. Check the "
                         f"problem_builds_dir and problem arguments."))
        sys.exit(1)

    return [exe_file], bin_dir, None

def get_python_runner(src_dir, src_template_dir, run_expected_tests):
    runner_file = os.path.join(src_template_dir, "problemtest.py")
    if not os.path.isfile(runner_file):
        print(logger.red(f"The python runner file {runner_file} does not exist."))
        sys.exit(1)

    env = os.environ.copy()
    python_path = env.get("PYTHONPATH", "")
    if python_path:
        env["PYTHONPATH"] = src_template_dir + os.pathsep + python_path
    else:
        env["PYTHONPATH"] = src_template_dir

    if run_expected_tests:
        env["OPENLEETCODE_EXPECTED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    return [sys.executable, runner_file], src_dir, env

def main():
    parser = argparse.ArgumentParser(
        description="OpenLeetCode problem builder. This script builds and "
                    "tests a LeetCode-like problems locally. Currently, it "
                    "supports the C++ and Python languages, but it can be "
                    "extended to support other languages.")
    parser.add_argument(
        "--language", "-l",
        choices=SUPPORTED_LANGUAGES,
        default="cpp",
        help="The programming language.")
    parser.add_argument(
        "--list-problems",
        action="store_true",
        default=False,
        help="List problems.")
    parser.add_argument(
        "--list-testcases",
        action="store_true",
        default=False,
        help="List testcases for a problem specified with '--problem' option.")
    parser.add_argument(
        "--problem", "-p",
        metavar='problem_name',
        default="TwoSum",
        type=str,
        help="Name of the problem to build and test. Default: TwoSum. Use "
        "--list-problems to list all problems.")
    parser.add_argument(
        "--problem_builds_dir", "-d",
        metavar='dir', 
        type=str, 
        help=("Specifies the directory with the problems. Typically, this is "
            "'./problem_builds'. If not provided, the script defaults to "
            "'./problem_builds' in the same directory as the executable."))
    parser.add_argument(
        "--run-expected-tests", "-r",
        action="store_true",
        default=False,
        help="Run the expected solution. Default: False.")
    parser.add_argument(
        "--testcase", "-t",
        metavar='testcase_name',
        default="All",
        type=str,
        help="Name of the testcase to run. '--testcase All' will run all "
        "testcases. Default: All.")
    parser.add_argument("--verbose", "-v",
                        action="store_true",
                        default=False,
                        help="Print verbose output")
    
    args = parser.parse_args()

    logger.set_verbose(args.verbose)

    openleetcode_dir = os.path.dirname(os.path.realpath(__file__))
    if args.problem_builds_dir is None:
        
        problem_builds_dir = openleetcode_dir
    else:
        problem_builds_dir = os.path.abspath(args.problem_builds_dir)

    if not os.path.isdir(problem_builds_dir):
        print(logger.red(f"The problems directory {problem_builds_dir} "
                         f"does not exist."))
        sys.exit(1)

    problems_dir = os.path.abspath(os.path.join(problem_builds_dir, "problems"))

    if not os.path.isdir(problems_dir):
        print(logger.red(f"The problems directory {problems_dir} does not exist."))
        sys.exit(1)

    if (args.list_problems):
        print("List of problems:")
        for problem in sorted(os.listdir(problems_dir),
                              key=lambda name: problemNumber(problems_dir,
                                                             name)):
            print(problem)
        sys.exit(0)

    problem_dir = os.path.join(problem_builds_dir, "problems", args.problem)
    if not os.path.isdir(problem_dir):
        print(logger.red(f"The problem directory {problem_dir} does not exist. "
                         f"Check the problem_builds_dir and problem "
                         f"arguments."))
        sys.exit(1)

    src_template_dir = os.path.join(problem_builds_dir, "languages",
                                    args.language)
    if not os.path.isdir(src_template_dir):
        print(logger.red(f"The source template directory {src_template_dir} "
                         f"does not exist. This usually happen when the "
                         f"language is not supported. Check the language "
                         f"argument."))
        sys.exit(1)

    src_dir = os.path.abspath(os.path.join(problem_dir, args.language))
    if not os.path.isdir(src_dir):
        print(logger.red(f"The source directory {src_dir} does not exist. This"
                         f" usually happen when the language is not supported."
                         f" Check the language argument."))
        sys.exit(1)

    build_dir = os.path.abspath(os.path.join(src_dir, "build"))
    
    testcases_dir = os.path.abspath(os.path.join(src_dir, "../testcases"))

    if (args.list_testcases):
        print("List of testcases:")
        for testcase in sorted(os.listdir(testcases_dir), key=naturalSort):
            if not testcase.startswith("_"):
                print(testcase.replace(".test", ""))
        sys.exit(0)
    
    if (args.testcase != "All"):
        testcase_file = os.path.join(testcases_dir, args.testcase + ".test")
        if not os.path.isfile(testcase_file):
            print(logger.red(f"The testcase file {testcase_file} does not "
                             "exist."))
            sys.exit(1)

    print("Running OpenLeetCode on problem " + args.problem +
          " for testcase " + args.testcase + " in language " + args.language)
    logger.log(f"Building the problem {args.problem} "
               f"in {args.language} language.")
    logger.log(f"OpenLeetCode directory: {openleetcode_dir}")
    logger.log(f"Problem directory: {problem_dir}")
    logger.log(f"Problems directory: {problems_dir}")
    logger.log(f"Problem builds directory: {problem_builds_dir}")
    logger.log(f"Source directory: {src_dir}")
    logger.log(f"Build directory: {build_dir}")
    logger.log(f"Template source directory: {src_template_dir}")
    logger.log(f"Testcases directory: {testcases_dir}")

    # Copy starter files only when they are missing. Copy harness files when
    # they are missing or out of date, so harness fixes reach problems that
    # were built before. Python runtime helpers run from the language template
    # directory instead of being copied here.
    skip_copy_files = set()
    if args.language == "python":
        skip_copy_files = {"problemtest.py", "treenode.py"}

    for file in os.listdir(src_template_dir):
        if file in skip_copy_files:
            continue
        src_file = os.path.join(src_template_dir, file)
        if not os.path.isfile(src_file):
            continue
        dst_file = os.path.join(src_dir, file)
        if not os.path.isfile(dst_file):
            needs_copy = True
        elif file in STARTER_FILES:
            needs_copy = False
        else:
            needs_copy = not filecmp.cmp(src_file, dst_file, shallow=False)
        if needs_copy:
            logger.log(f"Copying {src_file} to {dst_file}")
            shutil.copy(src_file, dst_file)
    
    if args.language == "cpp":
        solution_file_name = os.path.join(src_dir, "solution.cpp")
        solution_function_file_name = os.path.join(src_dir, "solutionfunction.h")
        if not os.path.isfile(solution_function_file_name):
            ret = functionextractor.get_function(solution_file_name,
                                                solution_function_file_name)
            logger.log(f"Extracted function name: {ret}")
            logger.log(f"Writing the function name to {solution_function_file_name}")

            if not ret:
                print(logger.red(f"Could not extract the function name from "
                                f"{solution_file_name}."))
                sys.exit(1)

    validation_schema_file = get_validation_schema_file(openleetcode_dir)
    if not os.path.isfile(validation_schema_file):
        print(logger.red(f"The validation schema file {validation_schema_file} "
                         f"does not exist."))
        sys.exit(1)
    
    with open(validation_schema_file, 'r') as f:
        try:
            schema = json.load(f)
        except Exception as e:
            print(logger.red(f"Error reading the validation schema file. "
                             f"error={e}"))
            sys.exit(1)
        resultsvalidator.set_schema(schema)

    if args.language == "cpp":
        exec_command, exec_cwd, exec_env = build_cpp(
            build_dir, src_dir, args.run_expected_tests)
    elif args.language == "python":
        exec_command, exec_cwd, exec_env = get_python_runner(
            src_dir, src_template_dir, args.run_expected_tests)
    else:
        print(logger.red(f"Unsupported language: {args.language}"))
        sys.exit(1)

    if isAnyOrder(problem_dir):
        exec_env = dict(exec_env if exec_env is not None else os.environ)
        exec_env[ANY_ORDER_ENV] = "1"

    if not os.path.isdir(testcases_dir):
        print(logger.red(f"The test directory {testcases_dir} does not exist. "
                         f"Check the problem_builds_dir and problem "
                         f"arguments."))
        sys.exit(1)
    
    if not os.path.isdir(TESTCAST_OUTPUT_DIR):
        os.mkdir(TESTCAST_OUTPUT_DIR)

    output_file_dir = os.path.abspath(os.path.join(TESTCAST_OUTPUT_DIR))

    ret, error_message = testrunner.runTests(exec_command,
                                             testcases_dir,
                                             output_file_dir,
                                             args.problem,
                                             args.testcase,
                                             cwd=exec_cwd,
                                             env=exec_env)

    if ret != 0:
        print(logger.red(f"Tests failed! Error: {error_message}"))
        sys.exit(1)

if __name__ == "__main__":
    main()
