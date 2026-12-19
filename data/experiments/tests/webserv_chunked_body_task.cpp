// Grader for task webserv_chunked_body (#011). Compile with the webserv
// sources and GoogleTest in the isolated build.
#include "../include/HttpRequest/HttpRequest.hpp"
#include "../include/Exceptions.hpp"
#include <gtest/gtest.h>
#include <string>

class TaskReader : public IReader {
public:
    explicit TaskReader(const std::string& data) : data_(data), pos_(0) {}
    int read(char buffer[], int len) {
        if (pos_ >= data_.size()) return 0;
        int n = 0;
        while (n < len && pos_ < data_.size()) buffer[n++] = data_[pos_++];
        return n;
    }
private:
    std::string data_;
    size_t pos_;
};

TEST(Task011Chunked, DecodesChunkedBody) {
    TaskReader reader(
        "POST /upload HTTP/1.1\r\n"
        "Transfer-Encoding: chunked\r\n\r\n"
        "5\r\nhello\r\n"
        "6\r\n world\r\n"
        "0\r\n\r\n");
    HttpRequest request;
    while (!request.isDone()) request.parseFromReader(reader);
    EXPECT_EQ(request.getBody().get(), "hello world");
}

TEST(Task011Chunked, RejectsMalformedHex) {
    TaskReader reader(
        "POST /upload HTTP/1.1\r\n"
        "Transfer-Encoding: chunked\r\n\r\n"
        "zz\r\nhello\r\n0\r\n\r\n");
    HttpRequest request;
    EXPECT_THROW(while (!request.isDone()) request.parseFromReader(reader),
                 ExceptionBadFraming);
}
