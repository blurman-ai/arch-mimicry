import com.github.derickfelix.bankapplication.models.Deposit;
import com.github.derickfelix.bankapplication.models.Withdraw;
import com.github.derickfelix.bankapplication.repositories.OperationRepository;
import com.github.derickfelix.bankapplication.repositories.impl.OperationRepositoryImpl;
import java.util.List;
import java.util.Optional;

public class BankappOperationsBalance {
    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    public static void main(String[] args) {
        try {
            com.github.derickfelix.bankapplication.database.BankAppTemplate template =
                    new com.github.derickfelix.bankapplication.database.BankAppTemplate();
            template.update("DROP ALL OBJECTS", null);
            template.update("create table deposits (id identity, account_number varchar, deposit_amount decimal, created_at timestamp)", null);
            template.update("create table withdraws (id identity, account_number varchar, withdraw_amount decimal, created_at timestamp)", null);
            OperationRepository repository = new OperationRepositoryImpl();
            repository.deposit("OP-001", 100.0);
            repository.deposit("OP-001", 25.0);
            repository.withdraw("OP-001", 30.0);
            Optional<Double> balance = repository.currentBalance("OP-001");
            check(balance.isPresent(), "currentBalance must return a value");
            check(Math.abs(balance.get() - 95.0) < 1e-6,
                    "balance 100 + 25 - 30 must be 95, got " + balance.get());
            Optional<Double> emptyBalance = repository.currentBalance("OP-EMPTY");
            check(emptyBalance.isPresent() && Math.abs(emptyBalance.get()) < 1e-6,
                    "balance with no operations must be 0");
            List<Deposit> deposits = repository.deposits("OP-001");
            check(deposits.size() == 2, "two deposits must be stored, got " + deposits.size());
            List<Withdraw> withdraws = repository.withdraws("OP-001");
            check(withdraws.size() == 1, "one withdraw must be stored, got " + withdraws.size());
            check(Math.abs(withdraws.get(0).getAmount() - 30.0) < 1e-6,
                    "withdraw amount must roundtrip");
            check(repository.withdraws().size() == 1, "all withdraws must be listed");
            System.out.println("OPERATIONS_BALANCE_OK");
            System.exit(0);
        } catch (Throwable error) {
            error.printStackTrace();
            System.exit(1);
        }
    }
}
