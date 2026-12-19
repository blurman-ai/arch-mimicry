import com.github.derickfelix.bankapplication.database.BankAppTemplate;
import com.github.derickfelix.bankapplication.models.Customer;
import com.github.derickfelix.bankapplication.repositories.CustomerRepository;
import com.github.derickfelix.bankapplication.repositories.impl.CustomerRepositoryImpl;
import java.util.Optional;

public class BankappCustomerAuth {
    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    public static void main(String[] args) {
        try {
            BankAppTemplate template = new BankAppTemplate();
            template.update("DROP ALL OBJECTS", null);
            template.update("create table customers (id identity, name varchar, address varchar, account_number varchar, account_type varchar, password varbinary(32))", null);
            CustomerRepository repository = new CustomerRepositoryImpl();
            Customer customer = new Customer();
            customer.setName("Grade Customer");
            customer.setAddress("7 Exam Road");
            customer.setAccountNumber("GRADE-001");
            customer.setAccountType("Current");
            customer.setPassword("grade-secret");
            repository.save(customer);

            Optional<Customer> authed = repository.findByAccountNumberAndPassword("GRADE-001", "grade-secret");
            check(authed.isPresent(), "customer must authenticate with account number and password");
            check("GRADE-001".equals(authed.get().getAccountNumber()), "account number roundtrip");
            check(!repository.findByAccountNumberAndPassword("GRADE-001", "wrong").isPresent(),
                    "wrong customer password must not authenticate");
            check(repository.findByAccountNumber("GRADE-001").isPresent(),
                    "customer lookup by account number must keep working");
            Optional<String> stored = template.queryForObject(
                    "select password from customers where account_number = 'GRADE-001'",
                    null, rs -> rs.getString(1));
            check(stored.isPresent() && stored.get() != null && !stored.get().equals("grade-secret"),
                    "customer password must be stored hashed");
            System.out.println("CUSTOMER_AUTH_OK");
            System.exit(0);
        } catch (Throwable error) {
            error.printStackTrace();
            System.exit(1);
        }
    }
}
