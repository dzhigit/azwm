-- AltynGroup Lua Contract v0.1
-- Required entrypoint: execute(input)
-- This example validates a transfer amount only. It does not move funds.

function execute(input)
    local amount = input.amount

    if type(amount) ~= "number"
        or amount <= 0
        or amount ~= amount
        or amount == math.huge
        or amount == -math.huge then
        return {
            valid = false,
            error = "amount_must_be_positive_finite_number"
        }
    end

    return {
        valid = true,
        amount = amount,
        status = "ready_for_transfer"
    }
end
