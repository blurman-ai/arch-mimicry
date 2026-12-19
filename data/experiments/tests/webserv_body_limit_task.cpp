// Grader for task webserv_body_limit_413 (#011).
#include "../include/HttpRequest/HttpRequest.hpp"
#include "../include/Exceptions.hpp"
#include <gtest/gtest.h>
#include <string>
#include <vector>

class TaskLimitReader : public IReader {
public:
    explicit TaskLimitReader(const std::string& data) : data_(data), pos_(0) {}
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

TEST(Task011Limit, RejectsContentLengthAboveLimit) {
    TaskLimitReader reader(
        "POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 64\r\n\r\n"
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");
    HttpRequest request;
    std::vector<Location> locations;
    EXPECT_THROW(while (!request.isDone())
                     request.parseFromReader(reader, locations, 32),
                 ExceptionPayloadTooLarge);
}

TEST(Task011Limit, AcceptsBodyWithinLimit) {
    TaskLimitReader reader(
        "POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 5\r\n\r\nhello");
    HttpRequest request;
    std::vector<Location> locations;
    while (!request.isDone()) request.parseFromReader(reader, locations, 32);
    EXPECT_EQ(request.getBody().get(), "hello");
}
