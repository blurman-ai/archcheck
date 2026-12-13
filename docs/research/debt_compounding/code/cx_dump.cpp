#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include "archcheck/scan/local_complexity_metrics.h"

namespace
{

std::string jsonEscape(const std::string &s)
{
  std::string out;
  for (const unsigned char c : s)
  {
    switch (c)
    {
    case '\\':
      out += "\\\\";
      break;
    case '"':
      out += "\\\"";
      break;
    case '\n':
      out += "\\n";
      break;
    case '\r':
      out += "\\r";
      break;
    case '\t':
      out += "\\t";
      break;
    default:
      if (c < 0x20)
      {
        constexpr char hex[] = "0123456789abcdef";
        out += "\\u00";
        out += hex[c >> 4];
        out += hex[c & 15];
      }
      else
        out += static_cast<char>(c);
    }
  }
  return out;
}

std::string readFile(const std::string &path, bool &ok)
{
  std::ifstream in(path, std::ios::binary);
  if (!in)
  {
    ok = false;
    return {};
  }
  std::ostringstream ss;
  ss << in.rdbuf();
  ok = true;
  return ss.str();
}

} // namespace

int main(int argc, char **argv)
{
  if (argc != 2)
  {
    std::cerr << "usage: cx_dump <root> < NUL-separated relative paths\n";
    return 2;
  }
  const std::string root = argv[1];
  std::ostringstream ss;
  ss << std::cin.rdbuf();
  const std::string input = ss.str();
  std::vector<std::string> paths;
  std::size_t pos = 0;
  while (pos < input.size())
  {
    const std::size_t nul = input.find('\0', pos);
    if (nul == std::string::npos)
    {
      paths.push_back(input.substr(pos));
      break;
    }
    paths.push_back(input.substr(pos, nul - pos));
    pos = nul + 1;
  }
  for (const std::string &rel : paths)
  {
    if (rel.empty())
      continue;
    bool ok = false;
    const std::string source = readFile(root + "/" + rel, ok);
    if (!ok)
    {
      std::cout << "{\"kind\":\"file_error\",\"path\":\"" << jsonEscape(rel) << "\"}\n";
      continue;
    }
    const auto functions = archcheck::scan::computeFileComplexity(source);
    for (const auto &fn : functions)
    {
      std::cout << "{\"kind\":\"function\",\"path\":\"" << jsonEscape(rel) << "\",\"function\":\""
                << jsonEscape(fn.qualifiedName) << "\",\"param_fingerprint\":\"" << jsonEscape(fn.paramFingerprint)
                << "\",\"param_arity\":" << fn.paramArity << ",\"start_line\":" << fn.startLine
                << ",\"end_line\":" << fn.endLine << ",\"meaningful_loc\":" << fn.meaningfulLoc
                << ",\"cx\":" << fn.score << ",\"structural\":" << fn.structuralCount
                << ",\"max_nesting\":" << fn.maxNesting << "}\n";
    }
  }
  return 0;
}
